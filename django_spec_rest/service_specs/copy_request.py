from __future__ import annotations

from typing import Any, TypeVar

RequestT = TypeVar("RequestT")


def copy_request(request: RequestT) -> RequestT:
    """Shallow-copy the caller's request so the derived one owns its own attributes."""
    clone: Any = object.__new__(type(request))
    clone.__dict__.update(request.__dict__)
    return clone
