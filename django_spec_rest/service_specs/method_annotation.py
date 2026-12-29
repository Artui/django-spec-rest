from __future__ import annotations

import functools
import importlib
import inspect
from collections.abc import Callable, Mapping
from enum import Enum
from types import SimpleNamespace
from typing import Any, Final, get_type_hints

from django_service_specs.schema.fragment_keywords import fragment_keywords

# What a raw OpenAPI schema and JSON Schema spell alike. The rest is dropped, which only widens
# the type: a ``$ref`` has no target outside the document, and 3.0's ``exclusiveMinimum: true``
# is no JSON Schema.
_SPELLED_ALIKE: Final = frozenset(
    {
        "type",
        "format",
        "enum",
        "items",
        "title",
        "description",
        "pattern",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "multipleOf",
        "minItems",
        "maxItems",
        "uniqueItems",
    }
)

# The ``OpenApiTypes`` members drf-spectacular maps narrower than what is sent: a ``Decimal``
# may leave as a string and a float as a number, and a ``timedelta`` is not ISO 8601 over HTTP.
_WIDENED: Final[Mapping[str, dict[str, str]]] = {"DECIMAL": {}, "DURATION": {"type": "string"}}


def method_annotation(method: Callable[..., Any]) -> Any:
    """What ``method`` declares it returns: drf-spectacular's override (unimported) or its hint."""
    if isinstance(method, functools.partial):
        method = method.func
    override = getattr(method, "_spectacular_annotation", {}).get("field")
    annotation = override or _return_hint(method)
    if isinstance(annotation, Enum):
        plumbing = importlib.import_module("drf_spectacular.plumbing")
        mapped = plumbing.get_openapi_type_mapping().get(annotation)
        annotation = _WIDENED.get(annotation.name, mapped)
    return _keywords(annotation) if isinstance(annotation, dict) else annotation


def _return_hint(method: Callable[..., Any]) -> Any:
    """The return hint alone: a parameter's may name what only a type checker imports."""
    function: Any = inspect.unwrap(method, stop=_states_its_own_return)
    returned = SimpleNamespace(__annotations__={"return": function.__annotations__["return"]})
    return get_type_hints(returned, globalns=function.__globals__)["return"]


def _states_its_own_return(wrapper: Any) -> bool:
    """Whether its return hint is no copy of the wrapped one, which 3.14 rebuilds equal."""
    own = getattr(wrapper, "__annotations__", {})
    wrapped = getattr(wrapper.__wrapped__, "__annotations__", {})
    return "return" in own and own["return"] != wrapped.get("return")


def _keywords(schema: Mapping[str, Any]) -> dict[str, Any]:
    """A raw OpenAPI schema as the keywords of an ``OutputField``, 3.0's ``nullable`` included."""
    declared = fragment_keywords(
        {key: value for key, value in schema.items() if key in _SPELLED_ALIKE}, output=True
    )
    if schema.get("nullable"):
        declared["nullable"] = True
    return declared
