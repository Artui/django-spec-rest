from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django_service_specs import Impersonating, PrincipalUnavailable


def may_impersonate(actor: Any, subject: Any) -> bool:
    """Named by ``SERVICE_SPECS_IMPERSONATION_POLICY``: staff may, as anybody who is not staff."""
    return actor.is_staff and not subject.is_staff


class ActsAsHeader:
    """A client asks to act as a customer by username, in ``X-Act-As``, on each request."""

    def get_principal(self, request: Any) -> Any:
        username = request.headers.get("X-Act-As")
        if username is None:
            return request.user
        subject = get_user_model().objects.filter(username=username).first()
        if subject is None:
            raise PrincipalUnavailable("No such customer.")
        return Impersonating(actor=request.user, subject=subject)
