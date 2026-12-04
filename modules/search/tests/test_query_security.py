"""Security and query engine tests: tenancy, visibility, SQL ACLs, facets, sanitization."""

from __future__ import annotations

from sm_search.indexing.service import upsert_documents
from sm_search.query.engine import search_admin, search_public, suggest_public
from sm_search.query.sanitize import build_snippet, clean_query
from sqlmodel import col

from tests.conftest import make_doc, make_memory_source


async def test_public_search_tenant_isolation_and_visibility(db_session) -> None:
    await upsert_documents(
        db_session,
        "acme",
        [
            make_doc(
                tenant_id="acme",
                doc_id="1",
                locale="en",
                title="Acme Public Launch",
                visibility="public",
                is_published=True,
            ),
            make_doc(
                tenant_id="acme",
                doc_id="2",
                locale="en",
                title="Acme Draft Launch",
                visibility="public",
                is_published=False,
            ),
            make_doc(
                tenant_id="acme",
                doc_id="3",
                locale="en",
                title="Acme Internal Launch",
                visibility="internal",
                is_published=True,
            ),
            make_doc(
                tenant_id="acme",
                doc_id="4",
                locale="en",
                title="Acme Private Launch",
                visibility="private",
                is_published=True,
            ),
            make_doc(
                tenant_id="acme",
                doc_id="5",
                locale="en",
                title="Acme Noindex Launch",
                visibility="public",
                is_published=True,
                index_in_search=False,
            ),
            make_doc(
                tenant_id="acme",
                doc_id="6",
                locale="de",
                title="Acme German Launch",
                visibility="public",
                is_published=True,
            ),
            make_doc(
                tenant_id="acme",
                doc_id="7",
                locale="",
                title="Acme Neutral Launch",
                visibility="public",
                is_published=True,
            ),
        ],
    )
    await upsert_documents(
        db_session,
        "other",
        [
            make_doc(
                tenant_id="other",
                doc_id="99",
                locale="en",
                title="Other Tenant Launch",
                visibility="public",
                is_published=True,
            ),
        ],
    )

    src = make_memory_source("articles", {})
    resp = await search_public(db_session, "acme", "Launch", [src], locale="en")
    assert resp.total == 2
    assert {h.doc_id for h in resp.hits} == {"1", "7"}
    assert [(f.source_id, f.count) for f in resp.facets] == [("articles", 2)]

    # Suggestions only return public published indexable titles for the bound tenant.
    suggestions = await suggest_public(db_session, "acme", "Launch", locale="en")
    assert {s["doc_id"] for s in suggestions} == {"1", "7"}


async def test_admin_search_enforces_permissions_and_sql_visibility_on_hits_and_facets(
    db_session,
) -> None:
    await upsert_documents(
        db_session,
        "default",
        [
            make_doc(source_id="articles", doc_id="a1", title="Climate Report", is_published=True),
            make_doc(source_id="articles", doc_id="a2", title="Climate Draft", is_published=False),
            make_doc(
                source_id="images",
                doc_id="i1",
                title="Climate Photo Alice",
                owner_id="alice",
                is_published=True,
            ),
            make_doc(
                source_id="images",
                doc_id="i2",
                title="Climate Photo Bob",
                owner_id="bob",
                is_published=True,
            ),
        ],
    )

    articles_src = make_memory_source(
        "articles", {}, read_permissions=("news.view",), draft_permissions=("news.edit",)
    )
    images_src = make_memory_source(
        "images",
        {},
        read_permissions=("images.view",),
        draft_permissions=("images.edit",),
        sql_visibility_filter=lambda principal, model: (
            col(model.owner_id) == getattr(principal, "id", None)
        ),
    )

    class _User:
        def __init__(self, uid: str) -> None:
            self.id = uid

    # User with only news.view sees published articles only (zero count leakage).
    resp_viewer = await search_admin(
        db_session, "default", "Climate", [articles_src, images_src], {"news.view"}, _User("alice")
    )
    assert resp_viewer.total == 1
    assert [h.doc_id for h in resp_viewer.hits] == ["a1"]
    assert [(f.source_id, f.count) for f in resp_viewer.facets] == [("articles", 1)]

    # User with news.view + news.edit + images.view sees both articles + ONLY alice's image.
    resp_alice = await search_admin(
        db_session,
        "default",
        "Climate",
        [articles_src, images_src],
        {"news.view", "news.edit", "images.view"},
        _User("alice"),
    )
    assert resp_alice.total == 3
    assert {h.doc_id for h in resp_alice.hits} == {"a1", "a2", "i1"}
    assert {f.source_id: f.count for f in resp_alice.facets} == {"articles": 2, "images": 1}

    # User with no matching permissions gets fail-closed empty response.
    resp_none = await search_admin(
        db_session, "default", "Climate", [articles_src, images_src], set(), _User("alice")
    )
    assert resp_none.total == 0
    assert resp_none.hits == ()
    assert resp_none.facets == ()


async def test_query_sanitization_and_like_wildcard_escaping(db_session) -> None:
    long_q = " ".join(f"tok{i}" for i in range(30))
    cleaned = clean_query(long_q)
    assert len(cleaned.split(" ")) == 12
    assert len(clean_query("a" * 500)) == 200

    snippet = build_snippet("T", "<b>Hello</b> <script>alert(1)</script> world", "", "world")
    assert "<script>" not in snippet
    assert "<b>" not in snippet
    assert "world" in snippet

    # Literal '%' in query must not act as a SQL LIKE wildcard matching unrelated rows.
    await upsert_documents(
        db_session,
        "default",
        [
            make_doc(doc_id="1", title="100% Renewable Energy"),
            make_doc(doc_id="2", title="Unrelated Document"),
        ],
    )
    src = make_memory_source("articles", {})
    resp = await search_public(db_session, "default", "100%", [src])
    assert [h.doc_id for h in resp.hits] == ["1"]


async def test_admin_search_enforces_default_document_acls_and_facets(db_session) -> None:
    """Finding 1: private owner_id, required_permission, and allowed_roles enforced in SQL."""
    await upsert_documents(
        db_session,
        "default",
        [
            make_doc(
                source_id="articles",
                doc_id="bob-priv",
                title="Confidential Roadmap",
                visibility="private",
                owner_id="bob",
            ),
            make_doc(
                source_id="articles",
                doc_id="alice-priv",
                title="Confidential Notes",
                visibility="private",
                owner_id="alice",
            ),
            make_doc(
                source_id="articles",
                doc_id="perm-gated",
                title="Confidential Finance",
                visibility="internal",
                required_permission="secret.read",
            ),
            make_doc(
                source_id="articles",
                doc_id="role-gated",
                title="Confidential Audit",
                visibility="internal",
                allowed_roles=("auditor",),
            ),
            make_doc(
                source_id="vault",
                doc_id="vault-only-bob",
                title="Confidential Vault",
                visibility="private",
                owner_id="bob",
            ),
        ],
    )

    articles_src = make_memory_source("articles", {}, read_permissions=("articles.view",))
    vault_src = make_memory_source("vault", {}, read_permissions=("articles.view",))

    class _Principal:
        def __init__(self, uid: str, roles: tuple[str, ...] = ()) -> None:
            self.id = uid
            self.roles = roles

    # Alice without secret.read or auditor role sees ONLY her own private doc; vault facet is 0.
    resp_alice = await search_admin(
        db_session,
        "default",
        "Confidential",
        [articles_src, vault_src],
        {"articles.view"},
        _Principal("alice"),
    )
    assert resp_alice.total == 1
    assert [h.doc_id for h in resp_alice.hits] == ["alice-priv"]
    assert {f.source_id: f.count for f in resp_alice.facets} == {"articles": 1}

    # Wildcard permission + auditor role unlocks perm-gated and role-gated, never Bob's private doc.
    resp_auditor = await search_admin(
        db_session,
        "default",
        "Confidential",
        [articles_src, vault_src],
        {"articles.view", "secret.*"},
        _Principal("alice", roles=("auditor",)),
    )
    assert {h.doc_id for h in resp_auditor.hits} == {"alice-priv", "perm-gated", "role-gated"}
    assert resp_auditor.total == 3
