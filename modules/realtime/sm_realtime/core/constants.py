"""Names shared by the realtime module's server components."""

from typing import Final

MODULE_NAME: Final = "realtime"
PACKAGE: Final = "sm_realtime"
LOCALE_NAMESPACE: Final = "realtime"

ROUTE_PREFIX_API: Final = "/api/realtime"
VIEW_PREFIX: Final = "/realtime"
ADMIN_PREFIX: Final = "/admin/realtime"
MENU_URL: Final = f"{ADMIN_PREFIX}/"
MENU_LABEL: Final = "Realtime diagnostics"
MENU_LABEL_KEY: Final = "realtime.diagnostics.title"
MENU_GROUP: Final = "system"
MENU_KEY: Final = "realtime.diagnostics"
MENU_ICON: Final = "activity"
MENU_ORDER: Final = 530
STREAM_PATH: Final = "/stream"
STREAM_URL: Final = f"{VIEW_PREFIX}{STREAM_PATH}"

PERM_GROUP: Final = "realtime"
PERM_GROUP_KEY: Final = "realtime.permission_group"
PERM_VIEW_DIAGNOSTICS: Final = "realtime.view_diagnostics"
ROLE_ADMIN: Final = "admin"

CHANNEL_DIAGNOSTICS: Final = "realtime.diagnostics"
CHANNEL_REDIS: Final = "sm.realtime"
CHANNEL_SESSION_VERSION: Final = "users.session_version"
CHANNEL_PERMISSIONS: Final = "permissions"
CHANNEL_USER_GRANTS: Final = "permissions.user_grants"
CHANNEL_ROLE_GRANTS: Final = "permissions.role_grants"
CHANNEL_TENANT_MEMBERSHIP: Final = "tenants.membership"
CHECK_REDIS: Final = "realtime.redis"
HEADER_STREAM: Final = "X-SM-Realtime-Stream"

_PAGE_DIAGNOSTICS: Final = f"{MODULE_NAME}/Diagnostics"
# Optional dependencies are matched against ModuleMeta.name, not entry point names.
_MODULE_BACKGROUND_TASKS: Final = "BackgroundTasks"
# Ordered after Auth so OriginStreamMiddleware is added later, i.e. wraps it.
_MODULE_AUTH: Final = "Auth"
