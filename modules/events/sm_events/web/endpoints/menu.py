"""The events console's sidebar entries."""

from simple_module_core.web.menu import MenuItem

from sm_events.core import constants as c


def menu_items() -> list[MenuItem]:
    return [
        MenuItem(
            key=c.MENU_KEY_CALENDAR,
            label=c.MENU_LABEL_CALENDAR,
            label_key=c.MENU_LABEL_KEY_CALENDAR,
            url=c.CALENDAR_URL,
            icon=c.MENU_ICON_CALENDAR,
            order=20,
            group=c.MENU_GROUP,
            permissions=[c.PERM_VIEW],
        ),
        MenuItem(
            key=c.MENU_KEY_EVENTS,
            parent=c.MENU_KEY_CALENDAR,
            label=c.MENU_LABEL_EVENTS,
            label_key=c.MENU_LABEL_KEY_EVENTS,
            url=c.EVENTS_URL,
            icon=c.MENU_ICON_EVENTS,
            order=10,
            group=c.MENU_GROUP,
            permissions=[c.PERM_VIEW],
        ),
        MenuItem(
            key=c.MENU_KEY_CALENDARS,
            parent=c.MENU_KEY_CALENDAR,
            label=c.MENU_LABEL_CALENDARS,
            label_key=c.MENU_LABEL_KEY_CALENDARS,
            url=c.CALENDARS_URL,
            icon=c.MENU_ICON_CALENDARS,
            order=20,
            group=c.MENU_GROUP,
            permissions=[c.PERM_VIEW],
        ),
        MenuItem(
            key=c.MENU_KEY_REMINDERS,
            parent=c.MENU_KEY_CALENDAR,
            label=c.MENU_LABEL_REMINDERS,
            label_key=c.MENU_LABEL_KEY_REMINDERS,
            url=c.REMINDERS_URL,
            icon=c.MENU_ICON_REMINDERS,
            order=30,
            group=c.MENU_GROUP,
            permissions=[c.PERM_VIEW],
        ),
        MenuItem(
            key=c.MENU_KEY_CATEGORIES,
            parent=c.MENU_KEY_CALENDAR,
            label=c.MENU_LABEL_CATEGORIES,
            label_key=c.MENU_LABEL_KEY_CATEGORIES,
            url=c.CATEGORIES_URL,
            icon=c.MENU_ICON_CATEGORIES,
            order=40,
            group=c.MENU_GROUP,
            permissions=[c.PERM_VIEW, c.PERM_MANAGE],
        ),
        MenuItem(
            key=c.MENU_KEY_IMPORT,
            parent=c.MENU_KEY_CALENDAR,
            label=c.MENU_LABEL_IMPORT,
            label_key=c.MENU_LABEL_KEY_IMPORT,
            url=c.IMPORT_URL,
            icon=c.MENU_ICON_IMPORT,
            order=50,
            group=c.MENU_GROUP,
            permissions=[c.PERM_VIEW, c.PERM_MANAGE],
        ),
    ]
