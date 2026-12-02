"""Reviewing ``caption`` step results and projecting accepted alt text to public gallery."""

from __future__ import annotations

import uuid

import pytest
from sm_images.core.tenancy import DEFAULT_TENANT, tenant_scope
from sm_images.models import PromptResult
from sm_images.models.enums import ReviewStatus, StepStatus
from sm_images.pipeline.steps.caption import CAPTION_OUTPUT_SCHEMA, CAPTION_STEP_ID

from tests.support.access import EDITOR, OWNER, STRANGER, VIEWER, headers
from tests.support.prompts import BASE
from tests.support.serve import seed_gallery


def _public_list(slug: str) -> str:
    return f"/api/images/public/c/{slug}/images"


async def _seed_caption(
    session_factory,
    image_id: uuid.UUID,
    caption: str,
    *,
    tenant_id: str = DEFAULT_TENANT,
    review_status: ReviewStatus = ReviewStatus.UNREVIEWED,
    reviewed_data: dict | None = None,
) -> int:
    async with session_factory() as s:
        with tenant_scope(tenant_id):
            row = PromptResult(
                prompt_id=None,
                step=CAPTION_STEP_ID,
                image_id=image_id,
                status=StepStatus.COMPLETED,
                result_data={"caption": caption},
                prompt_revision=1,
                model_name="fake-vision",
                review_status=review_status,
                reviewed_data=reviewed_data,
            )
            s.add(row)
            await s.commit()
            assert row.id is not None
            return row.id


async def _alt_by_id(client, slug: str) -> dict[str, str | None]:
    got = await client.get(_public_list(slug))
    assert got.status_code == 200, got.text
    return {item["id"]: item["alt"] for item in got.json()["items"]}


async def test_caption_review_lifecycle_controls_public_gallery_alt(client, storage):
    g = await seed_gallery(client.db_state.session_factory, storage)
    pub_cid = str(g.ids["pub"])
    pub_slug = g.slugs["pub"]
    img_plain = g.ids["pub.plain"]
    img_blurred = g.ids["pub.blurred"]

    rid = await _seed_caption(
        client.db_state.session_factory, img_plain, "A sunny meadow with wildflowers."
    )

    # Unreviewed caption appears in the review queue for editors, never in public alt.
    assert await _alt_by_id(client, pub_slug) == {str(img_plain): None, str(img_blurred): None}

    q = await client.get(f"{BASE}/collections/{pub_cid}/review", headers=headers(OWNER))
    assert q.status_code == 200, q.text
    (item,) = q.json()["items"]
    assert item["id"] == rid
    assert item["prompt_id"] is None
    assert item["step"] == CAPTION_STEP_ID
    assert item["prompt_name"] == "Caption"
    assert item["output_schema"] == CAPTION_OUTPUT_SCHEMA
    assert item["result_data"] == {"caption": "A sunny meadow with wildflowers."}

    # Permissions: viewer and stranger cannot edit a public collection (403);
    # a private collection hides its existence from strangers (404).
    body = {"action": "accept", "version": item["version"]}
    assert (
        await client.post(f"{BASE}/prompt-results/{rid}/review", json=body, headers=headers(VIEWER))
    ).status_code == 403
    assert (
        await client.post(
            f"{BASE}/prompt-results/{rid}/review", json=body, headers=headers(STRANGER)
        )
    ).status_code == 403
    priv_rid = await _seed_caption(client.db_state.session_factory, g.ids["priv.plain"], "Private.")
    assert (
        await client.post(
            f"{BASE}/prompt-results/{priv_rid}/review", json=body, headers=headers(STRANGER)
        )
    ).status_code == 404

    # Accepting exposes the caption as alt text in the public gallery.
    accepted = await client.post(
        f"{BASE}/prompt-results/{rid}/review", json=body, headers=headers(OWNER)
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["item"]["review_status"] == "accepted"
    assert await _alt_by_id(client, pub_slug) == {
        str(img_plain): "A sunny meadow with wildflowers.",
        str(img_blurred): None,
    }

    # Correcting replaces the public alt text with the human-corrected caption.
    v2 = accepted.json()["item"]["version"]
    corrected = await client.post(
        f"{BASE}/prompt-results/{rid}/review",
        json={"action": "correct", "data": {"caption": "Wildflowers in a meadow."}, "version": v2},
        headers=headers(OWNER),
    )
    assert corrected.status_code == 200, corrected.text
    assert await _alt_by_id(client, pub_slug) == {
        str(img_plain): "Wildflowers in a meadow.",
        str(img_blurred): None,
    }

    # Rejecting immediately removes the caption from the public gallery alt text.
    v3 = corrected.json()["item"]["version"]
    rejected = await client.post(
        f"{BASE}/prompt-results/{rid}/review",
        json={"action": "reject", "version": v3},
        headers=headers(OWNER),
    )
    assert rejected.status_code == 200, rejected.text
    assert await _alt_by_id(client, pub_slug) == {str(img_plain): None, str(img_blurred): None}


async def test_caption_correction_validates_schema(client, storage):
    g = await seed_gallery(client.db_state.session_factory, storage)
    pub_cid = str(g.ids["pub"])
    rid = await _seed_caption(client.db_state.session_factory, g.ids["pub.plain"], "Initial.")
    item = (
        await client.get(f"{BASE}/collections/{pub_cid}/review", headers=headers(OWNER))
    ).json()["items"][0]

    for bad in ({}, {"caption": ""}, {"caption": 123}, {"caption": "x" * 501}):
        res = await client.post(
            f"{BASE}/prompt-results/{rid}/review",
            json={"action": "correct", "data": bad, "version": item["version"]},
            headers=headers(OWNER),
        )
        assert (res.status_code, res.json()["code"]) == (422, "invalid_review_data"), bad


@pytest.mark.unbound_tenant
async def test_caption_tenant_isolation_in_public_gallery(client, storage):
    with tenant_scope(DEFAULT_TENANT):
        g = await seed_gallery(client.db_state.session_factory, storage)
    img_plain = g.ids["pub.plain"]

    # An accepted caption under another tenant must never appear for default tenant.
    await _seed_caption(
        client.db_state.session_factory,
        img_plain,
        "Foreign tenant caption.",
        tenant_id="other-tenant",
        review_status=ReviewStatus.ACCEPTED,
        reviewed_data={"caption": "Foreign tenant caption."},
    )
    assert (await _alt_by_id(client, g.slugs["pub"]))[str(img_plain)] is None
    assert EDITOR


async def test_failed_rerun_of_accepted_caption_can_still_be_withdrawn(client, storage):
    from sqlalchemy import update

    g = await seed_gallery(client.db_state.session_factory, storage)
    pub_cid = str(g.ids["pub"])
    pub_slug = g.slugs["pub"]
    img_plain = g.ids["pub.plain"]

    rid = await _seed_caption(
        client.db_state.session_factory,
        img_plain,
        "A stone bridge in fog.",
        review_status=ReviewStatus.ACCEPTED,
        reviewed_data={"caption": "A stone bridge in fog."},
    )
    # Simulate a failed rerun: status becomes FAILED while the accepted verdict is retained.
    async with client.db_state.session_factory() as s:
        await s.execute(
            update(PromptResult)
            .where(PromptResult.id == rid)
            .values(status=StepStatus.FAILED, error="ai_error: timeout")
        )
        await s.commit()

    # The retained caption is still visible publicly and remains in the accepted review queue.
    assert (await _alt_by_id(client, pub_slug))[str(img_plain)] == "A stone bridge in fog."
    q = await client.get(
        f"{BASE}/collections/{pub_cid}/review?status=accepted", headers=headers(OWNER)
    )
    assert q.status_code == 200, q.text
    (item,) = q.json()["items"]
    assert item["id"] == rid

    # Rejecting withdraws the retained caption from the public gallery.
    rejected = await client.post(
        f"{BASE}/prompt-results/{rid}/review",
        json={"action": "reject", "version": item["version"]},
        headers=headers(OWNER),
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["item"]["review_status"] == "rejected"
    assert (await _alt_by_id(client, pub_slug))[str(img_plain)] is None

    # A failed result without a retained verdict is excluded from the queue and cannot be accepted.
    q_after = await client.get(
        f"{BASE}/collections/{pub_cid}/review?status=all", headers=headers(OWNER)
    )
    assert q_after.json()["items"] == []
    retry_accept = await client.post(
        f"{BASE}/prompt-results/{rid}/review",
        json={"action": "accept", "version": rejected.json()["item"]["version"]},
        headers=headers(OWNER),
    )
    assert (retry_accept.status_code, retry_accept.json()["code"]) == (409, "review_stale")

    # A failed retained row whose model output is empty cannot be accepted either.
    empty_rid = await _seed_caption(
        client.db_state.session_factory,
        g.ids["pub.blurred"],
        "Temporary.",
        review_status=ReviewStatus.CORRECTED,
        reviewed_data={"caption": "Manual alt text."},
    )
    async with client.db_state.session_factory() as s:
        await s.execute(
            update(PromptResult)
            .where(PromptResult.id == empty_rid)
            .values(status=StepStatus.FAILED, result_data=None, result_text=None)
        )
        await s.commit()
    (empty_item,) = (
        await client.get(
            f"{BASE}/collections/{pub_cid}/review?status=corrected", headers=headers(OWNER)
        )
    ).json()["items"]
    bad_accept = await client.post(
        f"{BASE}/prompt-results/{empty_rid}/review",
        json={"action": "accept", "version": empty_item["version"]},
        headers=headers(OWNER),
    )
    assert (bad_accept.status_code, bad_accept.json()["code"]) == (409, "review_stale")


async def test_public_single_image_endpoint_exposes_only_accepted_caption(client, storage):
    g = await seed_gallery(client.db_state.session_factory, storage)
    pub_slug = g.slugs["pub"]
    img_plain = g.ids["pub.plain"]
    img_blurred = g.ids["pub.blurred"]

    # Unreviewed caption is withheld on the single-image public route too.
    await _seed_caption(client.db_state.session_factory, img_plain, "Unreviewed draft.")
    unrev = await client.get(f"/api/images/public/c/{pub_slug}/images/{img_plain}")
    assert unrev.status_code == 200, unrev.text
    assert unrev.json()["alt"] is None

    # Accepted caption is returned for map-opened images beyond the first gallery page.
    await _seed_caption(
        client.db_state.session_factory,
        img_blurred,
        "A quiet mountain lake.",
        review_status=ReviewStatus.ACCEPTED,
        reviewed_data={"caption": "A quiet mountain lake."},
    )
    acc = await client.get(f"/api/images/public/c/{pub_slug}/images/{img_blurred}")
    assert acc.status_code == 200, acc.text
    assert acc.json()["alt"] == "A quiet mountain lake."
    assert acc.json()["display_url"] == g.public_url("pub", "blurred", "display")

    # Private collection or unknown image returns 404 with no-store.
    priv = await client.get(f"/api/images/public/c/{g.slugs['priv']}/images/{g.ids['priv.plain']}")
    assert priv.status_code == 404
    assert priv.headers["cache-control"] == "no-store"
    missing = await client.get(f"/api/images/public/c/{pub_slug}/images/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.headers["cache-control"] == "no-store"


