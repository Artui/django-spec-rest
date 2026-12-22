from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django_service_specs import Impersonating, NotPermitted


def may_impersonate(actor: Any, subject: Any) -> bool:
    """Named by ``SERVICE_SPECS_IMPERSONATION_POLICY``: staff may, as anybody who is not staff."""
    return actor.is_staff and not subject.is_staff


class ActsAsHeader:
    """A client asks to act as a customer by username, in ``X-Act-As``, on each request."""

    def get_principal(self, request: Any) -> Any:
        username = request.headers.get("X-Act-As")
        # Anonymous is not looked up: the policy's 401 would tell a real username from none.
        if username is None or not request.user.is_authenticated:
            return request.user
        subject = get_user_model().objects.filter(username=username, is_active=True).first()
        if subject is None:
            raise NotPermitted()
        return Impersonating(actor=request.user, subject=subject)
