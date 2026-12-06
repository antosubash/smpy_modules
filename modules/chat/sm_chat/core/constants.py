"""Chat module constants.

Kept out of call sites so no module name, route, role, Inertia page, or
permission appears as a bare literal (see ``scripts/check_hardcoded_strings.py``).
"""

from __future__ import annotations

from typing import Final

PACKAGE: Final = "sm_chat"
LOCALE_NAMESPACE: Final = "chat"
MODULE_NAME: Final = "Chat"
DISPLAY_NAME: Final = "Chat"

AGENT_ID: Final = "chat.assistant"
AGENT_TITLE: Final = "Workspace Assistant"
AGENT_TIER: Final = "chat"

ROUTE_PREFIX_API: Final = "/api/chat"
ROUTE_CONTEXT: Final = "/context"
VIEW_PREFIX: Final = "/chat"
VIEW_INDEX: Final = "/"

MENU_URL: Final = f"{VIEW_PREFIX}/"
MENU_LABEL: Final = "Assistant"
MENU_LABEL_KEY: Final = "chat.menu.assistant"
MENU_KEY: Final = "chat.assistant"
MENU_ICON: Final = "message-square"
MENU_ORDER: Final = 15

# Modules this one depends on (value = that module's ModuleMeta.name).
_MODULE_AI: Final = "Ai"
_MODULE_SETTINGS: Final = "Settings"

# Inertia page identifier for ``modules/chat/sm_chat/pages/Index.tsx``.
_PAGE_INDEX: Final = f"{MODULE_NAME}/Index"

PERM_GROUP: Final = "chat"
PERM_GROUP_KEY: Final = "chat.permission_group"
PERM_USE: Final = "chat.use"
PERMISSIONS: Final = (PERM_USE,)

ROLE_ADMIN: Final = "admin"
ROLE_EDITOR: Final = "editor"
ROLE_VIEWER: Final = "viewer"
DEFAULT_ROLES: Final = (ROLE_ADMIN, ROLE_EDITOR, ROLE_VIEWER)

DEFAULT_MAX_REQUESTS: Final = 12
MIN_MAX_REQUESTS: Final = 1
DEFAULT_MAX_TOKENS: Final = 32_000
MIN_MAX_TOKENS: Final = 1

MAX_CURRENT_PATH_LENGTH: Final = 256
SUPPORTED_LOCALES: Final = frozenset({"en", "de"})
DEFAULT_LOCALE: Final = "en"
