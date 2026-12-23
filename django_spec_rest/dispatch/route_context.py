from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django_spec_rest.service_specs.utils import (
    edge_call_state,
)


def route_context(call_context: Mapping[str, Any]) -> Mapping[str, Any]:
    """The route's own context in the edge call in progress, the one ``build`` never answered."""
    return edge_call_state().call_context or call_context
