"""Named constants for the GeoWiki Demo sample module."""

from __future__ import annotations

MODULE_NAME = "GeoWikiDemo"
PACKAGE = "geowiki_demo"
LOCALE_NAMESPACE = "geowiki_demo"

ROUTE_PREFIX_API = "/api/geowiki-demo"
VIEW_PREFIX = "/geowiki-demo"

# Module dependency (by ModuleMeta.name)
DEP_AI = "Ai"

# Permissions
PERM_LABEL = "geowiki_demo.label"
PERM_REVIEW = "geowiki_demo.review"

# Menu entry
MENU_LABEL = "GeoWiki Demo"
MENU_LABEL_KEY = "geowiki_demo.menu.workspace"
MENU_URL = "/geowiki-demo/"
MENU_ICON = "Map"
MENU_ORDER = 85
MENU_GROUP = "AI"
MENU_GROUP_KEY = "geowiki_demo.menu.group"

# Inertia page name
PAGE_WORKSPACE = "GeoWikiDemo/Workspace"

# Registered agent identifier
AGENT_ASSISTANT_ID = "geowiki_demo.assistant"
AGENT_ASSISTANT_TITLE = "GeoWiki Field Assistant"

# Default campaign scope
DEFAULT_CAMPAIGN_ID = "evotrain-2026"
SCOPE_TYPE_CAMPAIGN = "campaign"

# Custom AG-UI event names emitted by tools during SSE streaming
EVENT_MAP_HIGHLIGHT = "map.highlight"
EVENT_MAP_PROPOSAL = "map.proposal"
EVENT_PARCEL_UPDATED = "parcel.updated"
