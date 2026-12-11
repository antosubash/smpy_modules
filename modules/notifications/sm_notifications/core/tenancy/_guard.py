"""The fail-closed tenancy guard behind :func:`sm_notifications.core.tenancy.install_guard`."""

from __future__ import annotations

from typing import Any

from simple_module_db.models.listeners import current_tenant_id
from simple_module_db.models.mixins import MultiTenantMixin
from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session

from sm_notifications.core.tenancy import ALL_TENANTS, TenantUnbound
from sm_notifications.models._base import Base

__all__ = ["install", "is_guarded", "owned"]

_owned_cache: dict[type, bool] = {}


def owned(cls: type) -> bool:
    """Is ``cls`` a tenant-owned notifications class? Cached: the hot path asks per statement."""
    found = _owned_cache.get(cls)
    if found is None:
        found = issubclass(cls, MultiTenantMixin) and issubclass(cls, Base)
        _owned_cache[cls] = found
    return found


def _on_execute(state: ORMExecuteState) -> None:
    if current_tenant_id.get() is not None:
        return
    if state.execution_options.get(ALL_TENANTS, False):
        return
    for mapper in state.all_mappers:
        if owned(mapper.class_):
            raise TenantUnbound(
                f"{mapper.class_.__name__} queried with no tenant bound; bind one with "
                "sm_notifications.core.tenancy.tenant_scope, or tag a deliberate cross-tenant read "
                "with sm_notifications.core.tenancy.all_tenants"
            )


def _on_flush(session: Session, _context: Any, _instances: Any) -> None:
    if current_tenant_id.get() is not None:
        return
    touched = [obj for obj in session.dirty if session.is_modified(obj)]
    for obj in (*session.new, *touched, *session.deleted):
        if owned(type(obj)):
            raise TenantUnbound(
                f"{type(obj).__name__} written with no tenant bound; bind one with "
                "sm_notifications.core.tenancy.tenant_scope"
            )


_FLAG = "_sm_notifications_tenant_guard"


def is_guarded(sync_session_class: Any) -> bool:
    """Read off the class itself, **not** ``event.contains``."""
    return bool(vars(sync_session_class).get(_FLAG, False))


def install(sync_session_class: Any) -> None:
    """Register both listeners once per session class."""
    if is_guarded(sync_session_class):
        return
    event.listen(sync_session_class, "do_orm_execute", _on_execute)
    event.listen(sync_session_class, "before_flush", _on_flush)
    setattr(sync_session_class, _FLAG, True)
