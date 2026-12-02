"""Endpoint behaviour: masking, keep-vs-replace-vs-clear, the test probe.

The app here is assembled by hand (news-conftest style): stub auth middleware
grants ai.manage, the module-global holder carries the settings, and
AiService.apply is monkeypatched to capture changes — persistence itself is
framework code with its own tests upstream.
"""

from __future__ import annotations

import inspect

import pytest
import pytest_asyncio
from pydantic_ai.models.test import TestModel
from sm_ai.contracts.schemas import AiSettingsUpdate
from sm_ai.core import constants, crypto, services
from sm_ai.web.service import AiService

from tests.support.ai_api_app import api_client
from tests.support.ai_test_stubs import GrantAll, fake_dns

SECRET = "test-secret-key-for-api"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SM_SECRET_KEY", SECRET)  # TestBuildChanges encrypts without a client
    yield
    services.reset()


@pytest_asyncio.fixture
async def client(monkeypatch):
    async with api_client(monkeypatch, GrantAll, secret=SECRET) as http:
        yield http


class TestGetSettings:
    async def test_masks_secrets(self, client):
        res = await client.get("/api/ai/settings")
        assert res.status_code == 200
        body = res.json()
        assert body["has_chat_api_key"] is True
        assert body["has_fast_api_key"] is False
        assert body["has_vision_api_key"] is False
        assert "chat_api_key" not in body
        assert "fast_api_key" not in body
        assert "vision_api_key" not in body

    async def test_defaults_visible(self, client):
        body = (await client.get("/api/ai/settings")).json()
        assert body["chat_provider"] == constants.PROVIDER_ANTHROPIC
        assert body["fast_provider"] == ""
        assert body["vision_provider"] == ""
        assert body["embedding_provider"] == ""
        assert body["agent_max_requests"] == 12
        assert body["agent_max_tokens"] == 32_000
        assert body["agent_request_timeout_seconds"] == 120
        assert body["thread_retention_days"] == 90
        assert body["max_attachment_bytes"] == 4 * 1024 * 1024
        assert body["max_attachments_per_turn"] == 4

    async def test_provider_lists_served(self, client):
        # The dropdowns render from these; the frontend holds no copy.
        body = (await client.get("/api/ai/settings")).json()
        assert body["chat_providers"] == list(constants.CHAT_PROVIDERS)
        assert body["embedding_providers"] == list(constants.EMBEDDING_PROVIDERS)


class TestBuildChanges:
    def test_blank_key_keeps_stored(self):
        changes = AiService.build_changes(
            AiSettingsUpdate(chat_model="claude-opus-5", chat_api_key="")
        )
        assert changes == {"chat_model": "claude-opus-5"}

    def test_new_key_is_encrypted(self, monkeypatch):
        monkeypatch.setenv("SM_SECRET_KEY", SECRET)
        changes = AiService.build_changes(AiSettingsUpdate(chat_api_key="sk-new"))
        assert changes["chat_api_key"].startswith(crypto.ENC_V2)
        assert crypto.decrypt_value(changes["chat_api_key"], "chat_api_key") == "sk-new"

    def test_key_is_stripped_before_encryption(self, monkeypatch):
        monkeypatch.setenv("SM_SECRET_KEY", SECRET)
        changes = AiService.build_changes(AiSettingsUpdate(chat_api_key="sk-new\n "))
        assert crypto.decrypt_value(changes["chat_api_key"], "chat_api_key") == "sk-new"

    def test_whitespace_only_key_keeps_stored(self):
        changes = AiService.build_changes(AiSettingsUpdate(chat_api_key="  \n"))
        assert changes == {}

    def test_clear_wins(self):
        changes = AiService.build_changes(
            AiSettingsUpdate(chat_api_key="sk-new", clear_chat_api_key=True)
        )
        assert changes["chat_api_key"] == ""

    def test_empty_update_no_changes(self):
        assert AiService.build_changes(AiSettingsUpdate()) == {}

    @pytest.mark.parametrize("slot", [constants.SLOT_FAST, constants.SLOT_VISION])
    def test_tier_keys_encrypted_and_clearable(self, monkeypatch, slot):
        monkeypatch.setenv("SM_SECRET_KEY", SECRET)
        key_field = f"{slot}_api_key"
        changes = AiService.build_changes(AiSettingsUpdate(**{key_field: "sk-tier"}))
        assert changes[key_field].startswith(crypto.ENC_V2)
        assert crypto.decrypt_value(changes[key_field], key_field) == "sk-tier"

        cleared = AiService.build_changes(AiSettingsUpdate(**{f"clear_{key_field}": True}))
        assert cleared[key_field] == ""


class TestPutSettings:
    async def test_put_applies_changes(self, client):
        res = await client.put("/api/ai/settings", json={"chat_model": "claude-sonnet-5"})
        assert res.status_code == 200
        assert client.applied == [{"chat_model": "claude-sonnet-5"}]

    async def test_unknown_provider_rejected(self, client):
        res = await client.put("/api/ai/settings", json={"chat_provider": "watsonx"})
        assert res.status_code == 422

    async def test_blank_chat_model_rejected(self, client):
        # A whitespace-only value would strip to "" in build_changes and
        # silently wipe the required chat model.
        res = await client.put("/api/ai/settings", json={"chat_model": "   "})
        assert res.status_code == 422

    async def test_provider_case_normalized(self, client):
        # resolve.py accepts env-seeded "Anthropic"; the API must too, or the
        # settings page cannot save anything until the provider is re-picked.
        res = await client.put("/api/ai/settings", json={"chat_provider": "Anthropic"})
        assert res.status_code == 200
        assert client.applied == [{"chat_provider": "anthropic"}]

    async def test_noop_put_does_not_apply(self, client):
        res = await client.put("/api/ai/settings", json={})
        assert res.status_code == 200
        assert client.applied == []


class TestSlotRequiresBaseUrl:
    """#164: openai_compatible has no default endpoint, so a blank URL is a 422
    on either slot — judged on the merged result, not only the payload."""

    @pytest.mark.parametrize("slot", list(constants.TEST_SLOTS))
    async def test_blank_url_rejected(self, client, slot):
        res = await client.put(
            "/api/ai/settings",
            json={f"{slot}_provider": "openai_compatible", f"{slot}_base_url": "  "},
        )
        assert res.status_code == 422
        assert res.json()["detail"][0]["loc"][-1] == f"{slot}_base_url"
        assert client.applied == []

    async def test_provider_alone_rejected_when_stored_url_blank(self, client):
        res = await client.put("/api/ai/settings", json={"embedding_provider": "openai_compatible"})
        assert res.status_code == 422

    async def test_with_url_accepted(self, client, monkeypatch):
        fake_dns(monkeypatch, {"vllm": ["93.184.216.34"]})  # public: see test_ai_base_url_api
        res = await client.put(
            "/api/ai/settings",
            json={
                "embedding_provider": "openai_compatible",
                "embedding_base_url": "http://vllm:8000/v1",
            },
        )
        assert res.status_code == 200

    async def test_clearing_the_url_of_a_stored_compatible_slot_rejected(self, client):
        services.current_settings().chat_provider = "openai_compatible"
        services.current_settings().chat_base_url = "http://vllm:8000/v1"
        res = await client.put("/api/ai/settings", json={"chat_base_url": ""})
        assert res.status_code == 422

    async def test_other_providers_need_no_url(self, client):
        res = await client.put(
            "/api/ai/settings", json={"embedding_provider": "openai", "embedding_base_url": ""}
        )
        assert res.status_code == 200


class TestEmbeddingDim:
    async def test_negative_rejected(self, client):
        res = await client.put("/api/ai/settings", json={"embedding_dim": -5})
        assert res.status_code == 422
        assert client.applied == []

    async def test_zero_and_positive_accepted(self, client):
        for dim in (0, 1536):
            res = await client.put("/api/ai/settings", json={"embedding_dim": dim})
            assert res.status_code == 200


class TestGuardrailsApi:
    async def test_valid_guardrails_accepted(self, client):
        res = await client.put(
            "/api/ai/settings",
            json={
                "agent_max_requests": 20,
                "agent_max_tokens": 64_000,
                "agent_request_timeout_seconds": 180,
                "thread_retention_days": 0,
                "max_attachment_bytes": 2 * 1024 * 1024,
                "max_attachments_per_turn": 2,
            },
        )
        assert res.status_code == 200
        assert client.applied == [
            {
                "agent_max_requests": 20,
                "agent_max_tokens": 64_000,
                "agent_request_timeout_seconds": 180,
                "thread_retention_days": 0,
                "max_attachment_bytes": 2 * 1024 * 1024,
                "max_attachments_per_turn": 2,
            }
        ]

    @pytest.mark.parametrize(
        "payload",
        [
            {"agent_max_requests": 0},
            {"agent_max_tokens": 0},
            {"agent_request_timeout_seconds": 0},
            {"thread_retention_days": -1},
            {"max_attachment_bytes": 0},
            {"max_attachments_per_turn": 0},
            {"fast_provider": "watsonx"},
            {"vision_provider": "watsonx"},
        ],
    )
    async def test_invalid_guardrails_or_tier_provider_rejected(self, client, payload):
        res = await client.put("/api/ai/settings", json=payload)
        assert res.status_code == 422
        assert client.applied == []


class TestTestEndpoint:
    @pytest.mark.parametrize(
        "slot", [constants.SLOT_FAST, constants.SLOT_VISION, constants.SLOT_EMBEDDING]
    )
    async def test_unconfigured_slot_reports_error(self, client, slot):
        res = await client.post("/api/ai/test", json={"slot": slot})
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is False
        assert body["code"] == "not_configured"

    async def test_chat_ok_with_test_model(self, client, monkeypatch):
        from sm_ai.connections import resolve

        monkeypatch.setattr(
            resolve, "build_chat_model", lambda settings, model_name=None, **kw: TestModel()
        )
        res = await client.post("/api/ai/test", json={"slot": constants.SLOT_CHAT})
        body = res.json()
        assert body["ok"] is True
        assert body["model"] == "claude-opus-5"

    @pytest.mark.parametrize("slot", [constants.SLOT_FAST, constants.SLOT_VISION])
    async def test_optional_tier_ok_with_test_model(self, client, monkeypatch, slot):
        from sm_ai.connections import resolve

        setattr(services.current_settings(), f"{slot}_model", f"{slot}-model-1")
        monkeypatch.setattr(
            resolve, "build_chat_model", lambda settings, model_name=None, **kw: TestModel()
        )
        res = await client.post("/api/ai/test", json={"slot": slot})
        body = res.json()
        assert body["ok"] is True
        assert body["model"] == f"{slot}-model-1"

    async def test_unknown_slot_rejected(self, client):
        res = await client.post("/api/ai/test", json={"slot": "video"})
        assert res.status_code == 422


class TestViewPageName:
    def test_view_renders_the_settings_page_constant(self):
        # The view renders via the constant (repo linter convention); pin the
        # constant's value so the page key stays aligned with pages/Settings.tsx
        # and the manifest prefix derived from ModuleMeta.name.
        from sm_ai.web.endpoints import views

        source = inspect.getsource(views)
        assert "constants._PAGE_SETTINGS" in source
        assert f"{constants.MODULE_NAME}/Settings" == constants._PAGE_SETTINGS
