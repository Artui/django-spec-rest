from __future__ import annotations

from typing import Any

from django_service_specs.types.impersonating import Impersonating


def seen_as(principal: Any) -> Any:
    """Whom a call's callables see as its ``user``: an impersonation's subject, else as handed."""
    return principal.subject if isinstance(principal, Impersonating) else principal
