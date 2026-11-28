"""Configure real framework principal resolution over the harness's mutable stores."""

from permissions.grants.principal import role_overlays
from simple_module_core.access.principals import PrincipalRegistry
from simple_module_core.user_directory import get_user_directory
from simple_module_db.queries.principals import bind_principal_registry


def bind_principals(app, state, *, multi):
    class Directory:
        async def get_many(self, db, ids, *, with_roles=False):
            return await get_user_directory(app).get_many(db, ids, with_roles=with_roles)

    async def membership(db, user_id, tenant_id):
        lookup = getattr(app.state, "tenant_members", None)
        if lookup is None or user_id not in await lookup(db, tenant_id, [user_id]):
            return None
        return "member"

    registry = PrincipalRegistry(
        permissions=app.state.sm.permissions,
        directory=Directory(),
        membership_role=membership,
        role_overlays=role_overlays,
        multi_tenant=multi,
        default_tenant="default",
    )
    bind_principal_registry(state.session_factory, registry)
    return registry
