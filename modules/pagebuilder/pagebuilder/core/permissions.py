"""Permission constants + suggested role map for the pagebuilder module.

The approval workflow carves three permissions out of what was
previously a single admin surface:

* ``pagebuilder.edit`` — draft, save, submit for review, restore.
* ``pagebuilder.publish`` — publish / unpublish directly.
* ``pagebuilder.approve`` — approve or reject a submitted page.

Enforcement reuses ``simple_module_hosting.permissions.RequiresPermission``
unchanged — re-exported here so endpoint code only needs one import.
"""

from __future__ import annotations

from collections.abc import Collection

from simple_module_core.access.permissions import grants
from simple_module_hosting.auth.permissions import RequiresPermission

__all__ = [
    "ALL_PERMISSIONS",
    "DEFAULT_ROLE_MAP",
    "PERM_APPROVE",
    "PERM_EDIT",
    "PERM_PUBLISH",
    "ROLE_APPROVER",
    "ROLE_EDITOR",
    "ROLE_PUBLISHER",
    "RequiresPermission",
    "may_read",
    "may_use_import_export",
]

PERM_EDIT = "pagebuilder.edit"
PERM_PUBLISH = "pagebuilder.publish"
PERM_APPROVE = "pagebuilder.approve"

ALL_PERMISSIONS: tuple[str, ...] = (PERM_EDIT, PERM_PUBLISH, PERM_APPROVE)

ROLE_EDITOR = "pagebuilder_editor"
ROLE_PUBLISHER = "pagebuilder_publisher"
ROLE_APPROVER = "pagebuilder_approver"

DEFAULT_ROLE_MAP: dict[str, list[str]] = {
    ROLE_EDITOR: [PERM_EDIT],
    ROLE_PUBLISHER: [PERM_EDIT, PERM_PUBLISH],
    ROLE_APPROVER: [PERM_EDIT, PERM_PUBLISH, PERM_APPROVE],
}


def may_use_import_export(held: Collection[str]) -> bool:
    """Whether *held* opens Import / Export: whoever may stage a restore or approve one.

    The one statement of the rule, shared by the route gate
    (``require_publish_or_approve``) and the sidebar entry (``pagebuilder.web.menu``).
    """
    return grants(held, PERM_PUBLISH) or grants(held, PERM_APPROVE)


def may_read(held: Collection[str]) -> bool:
    """Whether *held* opens the admin reads: drafts, revisions, layout, media (#346).

    Any one of the three permissions — there is no separate read permission. An
    approver who cannot edit still has to read what they approve, and every
    role in :data:`DEFAULT_ROLE_MAP` holds edit anyway. Shared by the router
    gate (``pagebuilder.web.access.require_reader``) and the sidebar entries
    (``pagebuilder.web.menu``), so the menu never offers a screen that 403s.
    """
    return any(grants(held, permission) for permission in ALL_PERMISSIONS)
