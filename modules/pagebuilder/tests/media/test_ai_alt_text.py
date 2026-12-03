"""Single-asset AI alt-text suggestion endpoint and thumbnail selection tests (#391)."""

from __future__ import annotations

import io
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from pagebuilder.media import ai_alt_text
from pagebuilder.models import MediaAsset, Page
from PIL import Image
from sm_ai.contracts import AiCallError, AiCallResult

from tests.support.app import _client_fixture

API = "/api/pagebuilder"


def _make_png(width: int = 800, height: int = 600) -> bytes:
    img = Image.new("RGB", (width, height), color=(20, 120, 200))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def _upload(client: AsyncClient, data: bytes | None = None, name: str = "hero.png") -> dict:
    payload = data if data is not None else _make_png()
    resp = await client.post(f"{API}/uploads", files={"file": (name, payload, "image/png")})
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
class TestSuggestAltTextSingle:
    async def test_sends_thumbnail_and_does_not_mutate_asset(
        self, authed_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        uploaded = await _upload(authed_client, _make_png(900, 600))
        asset_id = uploaded["id"]
        assert "w640" in uploaded["variants"]

        captured: dict[str, object] = {}

        async def fake_call(instruction, output_type, **kwargs):
            captured["instruction"] = instruction
            captured["output_type"] = output_type
            captured.update(kwargs)
            return AiCallResult(output='  "A bright blue banner"  ', model_name="vision-test")

        monkeypatch.setattr("sm_ai.contracts.call", fake_call)

        resp = await authed_client.post(f"{API}/uploads/{asset_id}/suggest-alt-text", json={})
        assert resp.status_code == 200, resp.text
        assert resp.headers.get("cache-control") == "private, no-store"
        body = resp.json()
        assert body == {
            "alt_text": "A bright blue banner",
            "locale": "en",
            "model_name": "vision-test",
        }
        assert captured["tier"] == "vision"
        assert captured["source"] == "pagebuilder:media_alt_text"
        assert "request_charge" in captured
        images = captured["images"]
        assert isinstance(images, list) and len(images) == 1
        assert images[0].media_type == "image/webp"

        # Asset alt_text must remain untouched until editor explicitly saves.
        detail = await authed_client.get(f"{API}/uploads/{asset_id}")
        assert detail.status_code == 200
        assert detail.json()["asset"]["alt_text"] == ""

    async def test_respects_explicit_and_page_content_locale(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts: list[str] = []

        async def fake_call(instruction, output_type, **kwargs):
            prompts.append(instruction)
            return AiCallResult(output="Blaues Banner", model_name="vision-test")

        monkeypatch.setattr("sm_ai.contracts.call", fake_call)

        async for client in _client_fixture(
            tmp_path,
            requires_auth=True,
            csrf_protect=False,
            inject_user=True,
            settings={"content_locales": ("en", "de")},
        ):
            uploaded = await _upload(client)
            asset_id = uploaded["id"]

            # Explicit locale
            resp = await client.post(
                f"{API}/uploads/{asset_id}/suggest-alt-text", json={"locale": "de"}
            )
            assert resp.status_code == 200
            assert resp.json()["locale"] == "de"
            assert "'de'" in prompts[-1]

            # Unsupported locale -> 422
            bad = await client.post(
                f"{API}/uploads/{asset_id}/suggest-alt-text", json={"locale": "xx"}
            )
            assert bad.status_code == 422

            # Inferred from sole page locale when omitted
            page_resp = await client.post(
                f"{API}/pages",
                json={
                    "title": "Startseite",
                    "slug": "startseite",
                    "locale": "de",
                    "draft_data": {
                        "content": [{"type": "Image", "props": {"src": uploaded["url"]}}]
                    },
                },
            )
            assert page_resp.status_code == 201
            inferred = await client.post(f"{API}/uploads/{asset_id}/suggest-alt-text", json={})
            assert inferred.status_code == 200
            assert inferred.json()["locale"] == "de"

    async def test_rejects_non_image_asset(self, tmp_path) -> None:
        async for client in _client_fixture(
            tmp_path, requires_auth=True, csrf_protect=False, inject_user=True
        ):
            # Insert a non-image MediaAsset directly in DB.
            app = client._transport.app  # type: ignore[union-attr]
            async with app.state.sm.db.session_factory() as db:
                asset = MediaAsset(
                    filename="doc.pdf",
                    original_filename="doc.pdf",
                    content_type="application/pdf",
                    size_bytes=100,
                    variants={},
                )
                db.add(asset)
                await db.commit()
                await db.refresh(asset)
                asset_id = asset.id

            resp = await client.post(f"{API}/uploads/{asset_id}/suggest-alt-text", json={})
            assert resp.status_code == 422

    @pytest.mark.parametrize(
        ("code", "expected_status"),
        [
            ("ai_not_configured", 503),
            ("quota_exceeded", 402),
            ("invalid_output", 502),
            ("ai_error", 502),
        ],
    )
    async def test_maps_ai_call_errors(
        self,
        authed_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
        code: str,
        expected_status: int,
    ) -> None:
        uploaded = await _upload(authed_client)
        monkeypatch.setattr("sm_ai.contracts.call", AsyncMock(side_effect=AiCallError(code)))  # type: ignore[arg-type]

        resp = await authed_client.post(f"{API}/uploads/{uploaded['id']}/suggest-alt-text", json={})
        assert resp.status_code == expected_status
        assert resp.json()["detail"] == code

    async def test_absent_sm_ai_returns_503(
        self, authed_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        uploaded = await _upload(authed_client)
        monkeypatch.setattr(ai_alt_text, "is_ai_installed", lambda: False)

        resp = await authed_client.post(f"{API}/uploads/{uploaded['id']}/suggest-alt-text", json={})
        assert resp.status_code == 503
        assert resp.json()["detail"] == "ai_not_configured"

    async def test_strips_metadata_from_small_original_without_variants(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Small originals with no pre-generated variants are always re-encoded without EXIF."""
        exif = Image.Exif()
        exif[0x010E] = "SECRET-GPS-MARKER-XYZ"
        img = Image.new("RGB", (64, 64), color=(10, 20, 30))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", exif=exif.tobytes())
        raw_jpeg = buf.getvalue()
        assert b"SECRET-GPS-MARKER-XYZ" in raw_jpeg

        sent_payloads: list[tuple[bytes, str]] = []

        async def fake_call(instruction, output_type, **kwargs):
            content = kwargs["images"][0]
            sent_payloads.append((content.data, content.media_type))
            return AiCallResult(output="Dark blue square", model_name="vision-test")

        monkeypatch.setattr("sm_ai.contracts.call", fake_call)

        async for client in _client_fixture(
            tmp_path, requires_auth=True, csrf_protect=False, inject_user=True
        ):
            app = client._transport.app  # type: ignore[union-attr]
            tdir = tmp_path / "media" / "default"
            tdir.mkdir(parents=True, exist_ok=True)
            (tdir / "small.jpg").write_bytes(raw_jpeg)
            async with app.state.sm.db.session_factory() as db:
                asset = MediaAsset(
                    filename="small.jpg",
                    original_filename="small.jpg",
                    content_type="image/jpeg",
                    size_bytes=len(raw_jpeg),
                    variants={},
                )
                db.add(asset)
                await db.commit()
                await db.refresh(asset)
                asset_id = asset.id

            resp = await client.post(f"{API}/uploads/{asset_id}/suggest-alt-text", json={})
            assert resp.status_code == 200, resp.text
            assert len(sent_payloads) == 1
            sent_bytes, sent_type = sent_payloads[0]
            assert sent_type == "image/webp"
            assert sent_bytes != raw_jpeg
            assert b"SECRET-GPS-MARKER-XYZ" not in sent_bytes

    async def test_corrupt_image_returns_422_without_calling_ai(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_call = AsyncMock()
        monkeypatch.setattr("sm_ai.contracts.call", mock_call)

        async for client in _client_fixture(
            tmp_path, requires_auth=True, csrf_protect=False, inject_user=True
        ):
            app = client._transport.app  # type: ignore[union-attr]
            tdir = tmp_path / "media" / "default"
            tdir.mkdir(parents=True, exist_ok=True)
            (tdir / "broken.jpg").write_bytes(b"\xff\xd8\xffcorrupt-not-a-valid-jpeg")
            async with app.state.sm.db.session_factory() as db:
                asset = MediaAsset(
                    filename="broken.jpg",
                    original_filename="broken.jpg",
                    content_type="image/jpeg",
                    size_bytes=27,
                    variants={},
                )
                db.add(asset)
                await db.commit()
                await db.refresh(asset)
                asset_id = asset.id

            resp = await client.post(f"{API}/uploads/{asset_id}/suggest-alt-text", json={})
            assert resp.status_code == 422
            mock_call.assert_not_awaited()

    async def test_auth_enforced(self, client: AsyncClient) -> None:
        unauth = await client.post(f"{API}/uploads/1/suggest-alt-text", json={})
        assert unauth.status_code == 401

    async def test_csrf_enforced(self, csrf_client: AsyncClient) -> None:
        no_csrf = await csrf_client.post(f"{API}/uploads/1/suggest-alt-text", json={})
        assert no_csrf.status_code == 403


class TestCleanAndPrompt:
    def test_clean_alt_text_strips_quotes_and_caps_length(self) -> None:
        assert ai_alt_text.clean_alt_text('  "Red   barn\nin snow" ') == "Red barn in snow"
        long_text = "x" * 600
        assert len(ai_alt_text.clean_alt_text(long_text)) == 500
        assert isinstance(Page.__tablename__, str)
