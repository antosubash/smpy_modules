"""The console's rail entries for newsletter, registered from ``module.py``."""

from __future__ import annotations

from simple_module_core.web.menu import MenuItem

from sm_newsletter.core import constants


def menu_items() -> list[MenuItem]:
    """The rail entries.

    Campaigns and Segments need ``newsletter.view``, Subscribers that and
    ``records.view``, Suppressions, Import and Settings ``newsletter.manage``.
    """
    return [
        MenuItem(
            key=constants.MENU_KEY_CAMPAIGNS,
            label=constants.MENU_LABEL_CAMPAIGNS,
            label_key=constants.MENU_LABEL_KEY_CAMPAIGNS,
            url=constants.MENU_URL,
            icon=constants.MENU_ICON_CAMPAIGNS,
            order=10,
            group=constants.MENU_GROUP,
            permissions=[constants.PERM_VIEW],
        ),
        MenuItem(
            key=constants.MENU_KEY_SEGMENTS,
            parent=constants.MENU_KEY_CAMPAIGNS,
            label=constants.MENU_LABEL_SEGMENTS,
            label_key=constants.MENU_LABEL_KEY_SEGMENTS,
            url=constants.SEGMENTS_URL,
            icon=constants.MENU_ICON_SEGMENTS,
            order=10,
            group=constants.MENU_GROUP,
            permissions=[constants.PERM_VIEW],
        ),
        MenuItem(
            key=constants.MENU_KEY_SUBSCRIBERS,
            parent=constants.MENU_KEY_CAMPAIGNS,
            label=constants.MENU_LABEL_SUBSCRIBERS,
            label_key=constants.MENU_LABEL_KEY_SUBSCRIBERS,
            url=constants.SUBSCRIBERS_URL,
            icon=constants.MENU_ICON_SUBSCRIBERS,
            order=20,
            group=constants.MENU_GROUP,
            permissions=[constants.PERM_VIEW, constants.PERM_RECORDS_VIEW],
        ),
        MenuItem(
            key=constants.MENU_KEY_SUPPRESSIONS,
            parent=constants.MENU_KEY_CAMPAIGNS,
            label=constants.MENU_LABEL_SUPPRESSIONS,
            label_key=constants.MENU_LABEL_KEY_SUPPRESSIONS,
            url=constants.SUPPRESSIONS_URL,
            icon=constants.MENU_ICON_SUPPRESSIONS,
            order=30,
            group=constants.MENU_GROUP,
            permissions=[constants.PERM_MANAGE],
        ),
        MenuItem(
            key=constants.MENU_KEY_IMPORT,
            parent=constants.MENU_KEY_CAMPAIGNS,
            label=constants.MENU_LABEL_IMPORT,
            label_key=constants.MENU_LABEL_KEY_IMPORT,
            url=constants.IMPORT_URL,
            icon=constants.MENU_ICON_IMPORT,
            order=40,
            group=constants.MENU_GROUP,
            permissions=[constants.PERM_MANAGE],
        ),
        MenuItem(
            key=constants.MENU_KEY_SETTINGS,
            parent=constants.MENU_KEY_CAMPAIGNS,
            label=constants.MENU_LABEL_SETTINGS,
            label_key=constants.MENU_LABEL_KEY_SETTINGS,
            url=constants.SETTINGS_URL,
            icon=constants.MENU_ICON_SETTINGS,
            order=50,
            group=constants.MENU_GROUP,
            permissions=[constants.PERM_MANAGE],
        ),
    ]
