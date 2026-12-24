from __future__ import annotations

import copy
from typing import Any, TypeVar

RequestT = TypeVar("RequestT")


def copy_request(request: RequestT) -> RequestT:
    """Shallow-copy the caller's request, by its class's ``__copy__`` where it defines one."""
    if hasattr(type(request), "__copy__"):
        return copy.copy(request)
    clone: Any = object.__new__(type(request))
    clone.__dict__.update(request.__dict__)
    return clone
