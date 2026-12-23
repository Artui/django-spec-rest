from __future__ import annotations

import inspect
from typing import Any

from django.core.exceptions import ImproperlyConfigured

# The chosen key, offered to an answer of a discriminated action and nowhere else.
_VARIANT = "variant"

_KEYWORD_KINDS = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)


def refuse_a_stray_variant(answer: Any, *, label: str, seat: str) -> None:
    """Refuse a callable answer naming ``variant`` where no discriminated action offers it."""
    declared = inspect.signature(answer).parameters.get(_VARIANT) if callable(answer) else None
    if declared is not None and declared.kind in _KEYWORD_KINDS:
        raise ImproperlyConfigured(
            f"{label}: `{seat}` declares `{_VARIANT}`, the key a DiscriminatedAction chose, and "
            "this action is not discriminated, so nothing would ever hand it. Remove it, or "
            "declare it on the action's own answer."
        )
