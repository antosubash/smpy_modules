"""Step state is JSON, produced and read through ``pydantic.TypeAdapter``.

Pydantic models, datetimes, decimals and the primitives (and lists and dicts
of them) serialize; anything else is refused when it is stored, never
encoded some other way.
"""

from __future__ import annotations

from typing import Any, overload

from pydantic import TypeAdapter
from pydantic_core import PydanticSerializationError

from sm_workflows.contracts.types import WorkflowError

_ANY: TypeAdapter[Any] = TypeAdapter(Any)


def dump_json(value: Any) -> Any:
    """``value`` as a JSON-compatible document; :class:`WorkflowError` if it has none."""
    try:
        return _ANY.dump_python(value, mode="json")
    except (PydanticSerializationError, TypeError, ValueError) as exc:
        raise WorkflowError(f"unserializable value: {exc}") from exc


@overload
def load_json(value: Any, model: None) -> Any: ...


@overload
def load_json[T](value: Any, model: type[T]) -> T: ...


def load_json[T](value: Any, model: type[T] | None) -> T | Any:
    """The stored document, validated into ``model`` when one is given."""
    if model is None:
        return value
    return TypeAdapter(model).validate_python(value)
