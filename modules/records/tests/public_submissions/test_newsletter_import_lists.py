"""The newsletter import contract's list creation, mapping targets and tag
choices (newsletter PR 7, task 1)."""

from __future__ import annotations

from typing import Any

import pytest
from simple_module_db.models.listeners import TenantIsolationError
from sm_records.contracts.newsletter import count_subscribers, subscription_lists
from sm_records.contracts.newsletter_admin import FieldChoice, list_fields
from sm_records.contracts.newsletter_import import (
    ImportTargets,
    InvalidListKey,
    ListExists,
    SubscriberFilterError,
    TagsFieldMissing,
    add_tag_choices,
    create_list,
    importable_fields,
    tag_choice_values,
)
from sm_records.core import events
from sm_records.core.tenancy import tenant_scope
from sm_records.models import RecordType
from sm_records.records.services import types as type_service
from sqlalchemy import select

from tests.support.app_harness import field
from tests.support.contract_app import contract_app
from tests.support.newsletter_contract import TENANT, seed_list, session, unbound
from tests.support.newsletter_http import LIST
from tests.support.newsletter_import import SETTINGS, new_list


async def _tag_values(site, key: str = "weekly") -> list[str]:
    async with session(site) as db:
        with unbound():
            fields = await list_fields(db, tenant_id=TENANT, type_key=key)
    return [c.value for f in fields if f.key == "tags" for c in f.choices]


async def _version(site, key: str = "weekly") -> int:
    async with session(site) as db:
        with tenant_scope(TENANT):
            rtype = (await db.execute(select(RecordType).where(RecordType.key == key))).scalar_one()
            return rtype.version


async def _targets(site, key: str = "weekly", tenant: str = TENANT) -> ImportTargets | None:
    async with session(site) as db:
        with unbound():
            return await importable_fields(db, tenant_id=tenant, type_key=key)


async def _add(site, labels, key: str = "weekly", tenant: str = TENANT) -> dict[str, str]:
    async with session(site) as db:
        with unbound():
            added = await add_tag_choices(
                db,
                tenant_id=tenant,
                type_key=key,
                labels=labels,
                app=contract_app(SETTINGS),
            )
            await events.commit(db)
    return added


async def test_create_list_is_a_subscription_list_with_names(site):
    assert await new_list(site) == "weekly"
    async with session(site) as db:
        with unbound():
            assert "weekly" in await subscription_lists(db, tenant_id=TENANT)
    targets = await _targets(site)
    assert targets is not None
    assert [f.key for f in targets.fields] == ["first_name", "last_name"]
    assert targets.tags == "creatable"
    async with session(site) as db:
        with tenant_scope(TENANT):
            rtype = (
                await db.execute(select(RecordType).where(RecordType.key == "weekly"))
            ).scalar_one()
            config: dict[str, Any] = rtype.public_submissions
            assert rtype.show_in_menu is True
    assert config["double_opt_in"] is True
    assert config["enabled"] is False


async def test_create_list_twice_raises_list_exists(site):
    await new_list(site)
    with pytest.raises(ListExists):
        await new_list(site)


async def test_create_list_bad_key_raises_invalid_list_key(site):
    with pytest.raises(InvalidListKey):
        await new_list(site, key="Bad Key")


async def test_importable_fields_skips_system_tags_and_unmappable(site):
    fields = [
        field("first_name", indexed=False),
        field("last_name", indexed=False),
        field("tags", "multiselect", choices=[{"value": "a", "label": "A"}]),
        field("age", "integer"),
        field("team", "select", choices=[{"value": "x", "label": "X"}]),
    ]
    async with session(site) as db:
        with tenant_scope(TENANT):
            await type_service.create_type(
                db,
                key="mixed",
                label="Mixed",
                fields_raw=fields,
                public_submissions={"kind": "subscription"},
                settings=SETTINGS,
            )
            await events.commit(db)
    targets = await _targets(site, "mixed")
    assert targets is not None
    assert [f.key for f in targets.fields] == ["first_name", "last_name", "team"]
    team = targets.fields[2]
    assert team.type == "select"
    assert [(c.value, c.label) for c in team.choices] == [("x", "X")]
    assert targets.tags == "present"


async def test_importable_fields_unknown_is_none_and_form_raises(site):
    assert await _targets(site, "nope") is None
    async with session(site) as db:
        with tenant_scope(TENANT):
            await type_service.create_type(
                db,
                key="contact",
                label="Contact",
                fields_raw=[field("name")],
                public_submissions={"kind": "form"},
                settings=SETTINGS,
            )
            await events.commit(db)
    with pytest.raises(SubscriberFilterError) as err:
        await _targets(site, "contact")
    assert err.value.reason == "not_a_list"


async def test_add_tag_choices_appends_once(site):
    await new_list(site)
    assert await _add(site, ["A", "B"]) == {"A": "A", "B": "B"}
    assert await _add(site, ["C", "B"]) == {"B": "B", "C": "C"}
    assert await _tag_values(site) == ["A", "B", "C"]
    version = await _version(site)
    assert await _add(site, ["A"]) == {"A": "A"}
    assert await _version(site) == version


async def test_add_tag_choices_resolves_under_the_lock(site):
    """The value rule runs against the stored choices: a comma, or a value another label
    holds, gets slug plus hash (and a counter while taken); a known label is reused."""
    await new_list(site)
    comma = (await _add(site, ["a, b"]))["a, b"]
    assert comma.startswith("a-b-") and "," not in comma
    taken = (await _add(site, [comma]))[comma]  # that value is held by "a, b"
    assert taken not in (comma, "a, b") and taken.startswith(comma)
    async with session(site) as db:
        with unbound():
            fields = await list_fields(db, tenant_id=TENANT, type_key="weekly")
    tags = next(f for f in fields if f.key == "tags")
    assert {c.value: c.label for c in tags.choices} == {comma: "a, b", taken: comma}
    assert tag_choice_values(["a, b", comma], tags.choices) == {"a, b": comma, comma: taken}


async def test_add_tag_choices_creates_field_on_empty_list(site):
    await new_list(site)
    await _add(site, ["a"])
    async with session(site) as db:
        with unbound():
            fields = await list_fields(db, tenant_id=TENANT, type_key="weekly")
            tags = next(f for f in fields if f.key == "tags")
            assert tags.many is True
            assert (
                await count_subscribers(
                    db, tenant_id=TENANT, type_key="weekly", filters=["tags:eq:a"]
                )
                == 0
            )
    assert (await _targets(site)).tags == "present"


async def test_add_tag_choices_refuses_populated_list_without_field(site):
    await seed_list(site.db_state, TENANT, "ada@example.org")  # fields: first_name + tags
    # a list without tags but with a subscriber
    from sm_records.records.services import records as record_service
    from sm_records.records.services._common import utcnow

    with tenant_scope(TENANT):
        async with site.db_state.session_factory() as db:
            rtype = await type_service.create_type(
                db,
                key="weekly",
                label="Weekly",
                public_submissions={"kind": "subscription"},
                settings=SETTINGS,
            )
            await record_service.create_record(
                db,
                rtype,
                data={},
                settings=SETTINGS,
                system={
                    "sm_email": "x@example.org",
                    "sm_status": "confirmed",
                    "sm_confirmed_at": utcnow(),
                    "sm_locale": "en",
                    "sm_nonce": "0" * 32,
                },
            )
            await events.commit(db)
    before = await _version(site)
    with pytest.raises(TagsFieldMissing):
        await _add(site, ["a"])
    assert await _version(site) == before
    assert (await _targets(site)).tags == "missing"


@pytest.mark.parametrize(
    "labels",
    [
        [f"v{i}" for i in range(501)],
        [""],
        ["l" * 101],
        ["a\x00"],
        ["a", "a"],
        "abc",
        [FieldChoice(value="a", label="A")],
    ],
    ids=["too_many", "empty", "long_label", "nul", "duplicate", "str", "not_str"],
)
async def test_add_tag_choices_validates(site, labels):
    await new_list(site)
    before = await _version(site)
    with pytest.raises(ValueError):
        await _add(site, labels)
    assert await _version(site) == before
    assert await _tag_values(site) == []


async def test_add_tag_choices_accepts_the_limits(site):
    """500 labels of 100 characters each: the largest ``add_tag_choices`` takes."""
    await new_list(site)
    labels = [f"{i:03d}" + "x" * 97 for i in range(500)]
    added = await _add(site, labels)
    assert set(added) == set(labels)
    assert len(await _tag_values(site)) == 500


async def test_import_lists_pin_the_tenant(site):
    with unbound():
        await seed_list(site.db_state, "other", "ada@example.org")
    assert await _targets(site, LIST, tenant="other") is not None
    assert await _targets(site, LIST, tenant=TENANT) is None
    assert await new_list(site, key=LIST) == LIST


async def test_bound_other_tenant_raises(site):
    async with session(site) as db:
        with tenant_scope(TENANT), pytest.raises(TenantIsolationError):
            await importable_fields(db, tenant_id="other", type_key="weekly")
        with tenant_scope(TENANT), pytest.raises(TenantIsolationError):
            await create_list(db, tenant_id="other", key="k", label="K", app=contract_app(SETTINGS))
