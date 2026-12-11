"""Close streams whose session, tenant membership or grants may have changed."""

from fastapi import FastAPI
from simple_module_core.eventing.invalidation import Invalidation, InvalidationBus

from sm_realtime.core import constants
from sm_realtime.core.settings import get_app_services


def subscribe_revocations(bus: InvalidationBus, app: FastAPI) -> None:
    def revoke(message: Invalidation) -> None:
        hub = get_app_services(app).hub
        if hub is not None:
            # Role invalidations carry a role name and can affect many users.
            user = None if message.channel == constants.CHANNEL_ROLE_GRANTS else message.key
            hub.revoke(user, "revoked")

    for channel in (
        constants.CHANNEL_SESSION_VERSION,
        constants.CHANNEL_PERMISSIONS,
        constants.CHANNEL_USER_GRANTS,
        constants.CHANNEL_ROLE_GRANTS,
        constants.CHANNEL_TENANT_MEMBERSHIP,
    ):
        bus.subscribe(channel, revoke)
