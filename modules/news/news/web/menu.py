"""The console's rail entries for news.

Out of :mod:`news.module` only to keep that file under the line cap; the
module still registers them, from ``register_menu_items``.
"""

from __future__ import annotations

from simple_module_core.web.menu import MenuItem

from news.core import constants


def menu_items() -> list[MenuItem]:
    """Articles with Categories and Trash nested beneath it.

    Roles stay empty: filtering is a plain intersection with no admin bypass,
    so a non-empty list hides the entry from everyone outside it.
    """
    return [
        MenuItem(
            key=constants.MENU_KEY_ARTICLES,
            label=constants.MENU_LABEL_ARTICLES,
            label_key=constants.MENU_LABEL_KEY_ARTICLES,
            url=constants.MENU_URL,
            permissions=[constants.PERM_VIEW],
            icon=constants.MENU_ICON,
            order=10,
            group=constants.MENU_GROUP,
        ),
        MenuItem(
            key=constants.MENU_KEY_CATEGORIES,
            parent=constants.MENU_KEY_ARTICLES,
            label=constants.MENU_LABEL_CATEGORIES,
            label_key=constants.MENU_LABEL_KEY_CATEGORIES,
            url=constants.MENU_URL_CATEGORIES,
            permissions=[constants.PERM_EDIT],
            icon=constants.MENU_ICON_CATEGORIES,
            order=10,
            group=constants.MENU_GROUP,
        ),
        # In the rail rather than behind a filter on the list: a trashed
        # article keeps its slug claimed, so an author who bins one and
        # cannot find it tries to recreate it and is told the URL is
        # taken by something they cannot see.
        MenuItem(
            key=constants.MENU_KEY_TRASH,
            parent=constants.MENU_KEY_ARTICLES,
            label=constants.MENU_LABEL_TRASH,
            label_key=constants.MENU_LABEL_KEY_TRASH,
            url=constants.MENU_URL_TRASH,
            permissions=[constants.PERM_EDIT],
            icon=constants.MENU_ICON_TRASH,
            order=20,
            group=constants.MENU_GROUP,
        ),
    ]
