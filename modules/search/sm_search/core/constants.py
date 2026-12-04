"""Search module constants.

Kept out of call sites so no module name, route, or permission appears as a
bare literal (enforced by ``scripts/check_hardcoded_strings.py``).
"""

from __future__ import annotations

from typing import Final

DISTRIBUTION: Final = "simple_module_search"
PACKAGE: Final = "sm_search"
AI_PACKAGE: Final = "sm_ai"
SETTING_INDEXING_PAUSED: Final = f"{PACKAGE}.indexing_paused"
MODULE_NAME: Final = "Search"
BASE_NAME: Final = "search"
LOCALE_NAMESPACE: Final = "search"

_MODULE_SETTINGS: Final = "Settings"
DEPENDS_ON: Final = (_MODULE_SETTINGS,)

ROUTE_PREFIX_API: Final = "/api/search"
# PR 1 mounts admin view at /admin/search-index so it does not collide with
# news's /admin/search before PR 2 retires news's duplicate screen.
ADMIN_VIEW_PREFIX: Final = "/admin/search-index"
ADMIN_VIEW_URL: Final = f"{ADMIN_VIEW_PREFIX}/"
PUBLIC_VIEW_PREFIX: Final = "/search"

PUBLIC_API_PATH: Final = f"{ROUTE_PREFIX_API}/public"
PUBLIC_SUGGEST_API_PATH: Final = f"{ROUTE_PREFIX_API}/public/suggest"
PUBLIC_METHODS: Final = frozenset({"GET", "HEAD"})

MENU_LABEL: Final = "Search index"
MENU_LABEL_KEY: Final = "search.menu.search"
MENU_GROUP: Final = "Find"
MENU_GROUP_KEY: Final = "search.menu.group_find"
MENU_ICON: Final = "search"
MENU_ORDER: Final = 15

PERM_GROUP: Final = "Search"
PERM_GROUP_KEY: Final = "search.permission_group"
PERM_VIEW: Final = "search.view"
PERM_MANAGE: Final = "search.manage"
PERMISSIONS: Final = (PERM_VIEW, PERM_MANAGE)

ROLE_ADMIN: Final = "admin"
ROLE_EDITOR: Final = "editor"
DEFAULT_ADMIN_ROLES: Final = (ROLE_ADMIN,)
DEFAULT_VIEW_ROLES: Final = (ROLE_ADMIN, ROLE_EDITOR)

_PAGE_ADMIN_INDEX: Final = "Search/AdminIndex"
_PAGE_PUBLIC_INDEX: Final = "Search/PublicIndex"

NOT_FOUND_DETAIL: Final = "Not found"
PRIVATE_CACHE_CONTROL: Final = "private, no-store"

MAX_QUERY_LEN: Final = 200
MAX_QUERY_TOKENS: Final = 12
MAX_SQLITE_TOKENS: Final = 6
DEFAULT_LIMIT: Final = 20
MAX_LIMIT: Final = 100
DEFAULT_SUGGEST_LIMIT: Final = 8
MAX_SUGGEST_LIMIT: Final = 20
HYBRID_CANDIDATE_K: Final = 50
RRF_K: Final = 60

DEFAULT_PUBLIC_RATE_LIMIT_PER_MINUTE: Final = 60
MIN_PUBLIC_RATE_LIMIT_PER_MINUTE: Final = 5
MAX_PUBLIC_RATE_LIMIT_PER_MINUTE: Final = 600

OUTBOX_ACTION_UPSERT: Final = "upsert"
OUTBOX_ACTION_DELETE: Final = "delete"
OUTBOX_ACTION_REINDEX: Final = "reindex_source"
OUTBOX_DRAIN_BATCH_SIZE: Final = 200
OUTBOX_MAX_ATTEMPTS: Final = 5

VISIBILITY_PUBLIC: Final = "public"
VISIBILITY_INTERNAL: Final = "internal"
VISIBILITY_PRIVATE: Final = "private"

COMPAT_EMBEDDING_MISMATCH_ID: Final = "search.embedding_dim_mismatch"
COMPAT_PGVECTOR_MISSING_ID: Final = "search.pgvector_extension_missing"
