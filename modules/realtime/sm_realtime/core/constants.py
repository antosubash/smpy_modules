"""Names shared by the realtime module's server components."""

from typing import Final

MODULE_NAME: Final = "realtime"
PACKAGE: Final = "sm_realtime"
LOCALE_NAMESPACE: Final = "realtime"

ROUTE_PREFIX_API: Final = "/api/realtime"
VIEW_PREFIX: Final = "/realtime"

PERM_GROUP: Final = "realtime"
PERM_GROUP_KEY: Final = "realtime.permission_group"
PERM_VIEW_DIAGNOSTICS: Final = "realtime.view_diagnostics"
ROLE_ADMIN: Final = "admin"

CHANNEL_DIAGNOSTICS: Final = "realtime.diagnostics"
CHANNEL_REDIS: Final = "sm.realtime"
CHECK_REDIS: Final = "realtime.redis"
HEADER_STREAM: Final = "X-SM-Realtime-Stream"

_PAGE_DIAGNOSTICS: Final = f"{MODULE_NAME}/Diagnostics"
# Optional dependencies are matched against ModuleMeta.name, not entry point names.
_MODULE_BACKGROUND_TASKS: Final = "BackgroundTasks"
