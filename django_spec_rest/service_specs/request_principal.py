from __future__ import annotations

from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django_service_specs.authorization.is_deactivated import is_deactivated
from django_service_specs.authorization.principal_unavailable import PrincipalUnavailable
from django_service_specs.types.unset import UNSET

from django_spec_rest.service_specs.seat_subject import seat_subject
from django_spec_rest.service_specs.translate_dispatch_errors import translate_dispatch_errors


def request_principal(request: Any, principal: Any = UNSET, *, view: Any = None) -> Any:
    """Whom a call of ``request`` runs as: ``principal``, else ``view``'s answer, else its user."""
    if principal is UNSET:
        handed = getattr(view, "handed_principal", None)
        if handed is not None:
            return handed(request)
        if hasattr(view, "get_principal"):
            raise ImproperlyConfigured(
                f"{type(view).__name__} defines get_principal() and is no view of "
                "django-spec-rest's, so its permission classes were asked about request.user. "
                "List ActionSerializerResolver, or another of its mixins, before DRF's viewset, or "
                "rename the method if it is not that hook."
            )
        return request.user
    if principal is None and request.user is not None:
        raise ImproperlyConfigured(
            "The principal of a request is None, which names nobody: get_principal() and "
            "principal= answer a user (request.user, anonymous included), an ActingFor or an "
            "Impersonating."
        )
    with translate_dispatch_errors():
        if is_deactivated(principal):
            raise PrincipalUnavailable()
        seat_subject(request, principal)
    return principal
