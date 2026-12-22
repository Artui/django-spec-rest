from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AnonymousUser, User
from django.test import override_settings
from django_service_specs import ActingFor, Impersonating
from rest_framework.authentication import BaseAuthentication
from rest_framework.test import APIRequestFactory

factory = APIRequestFactory()

ASKED: list[tuple[str, str]] = []
"""Each question the policy was asked, as the two usernames."""


def staff_may(actor: Any, subject: Any) -> bool:
    """Staff may log in as anybody who is not staff."""
    ASKED.append((actor.username, subject.username))
    return actor.is_staff and not subject.is_staff


def nobody_may(actor: Any, subject: Any) -> bool:
    return False


ALLOWED = override_settings(SERVICE_SPECS_IMPERSONATION_POLICY="tests.impersonation.staff_may")
REFUSED = override_settings(SERVICE_SPECS_IMPERSONATION_POLICY="tests.impersonation.nobody_may")
UNSET_POLICY = override_settings(SERVICE_SPECS_IMPERSONATION_POLICY=None)


class ByHeader(BaseAuthentication):
    """Authenticates whoever ``X-User`` names, as a token would."""

    def authenticate(self, request: Any) -> Any:
        name = request.headers.get("X-User")
        return None if name is None else (User.objects.get(username=name), f"token-{name}")

    def authenticate_header(self, request: Any) -> str:
        return "Token"


class AsHeader:
    """A host's hook: ``X-As`` impersonates, ``X-For`` is a chain, as a session key would."""

    authentication_classes = [ByHeader]

    def get_principal(self, request: Any) -> Any:
        if "X-As" in request.headers:
            subject = User.objects.get(username=request.headers["X-As"])
            return Impersonating(actor=request.user, subject=subject)
        if "X-For" in request.headers:
            return ActingFor((request.user, User.objects.get(username=request.headers["X-For"])))
        return request.user


def people() -> tuple[User, User]:
    """The support agent, who is staff, and the customer."""
    return (
        User.objects.create(username="agent", is_staff=True),
        User.objects.create(username="customer"),
    )


def call(view: Any, method: str = "get", data: Any = None, headers: Any = None, **kwargs: Any):
    """``view``'s rendered answer to the agent's request, by default as the customer."""
    sent = {"X-User": "agent", "X-As": "customer"} if headers is None else headers
    request = getattr(factory, method)("/", data, headers=sent)
    response = view(request, **kwargs)
    response.request_seen = request
    return response.render() if hasattr(response, "render") else response


def name_of(user: Any) -> str | None:
    """A user's name, a chain's as ``agent>customer``, or ``None`` for anonymous and nobody."""
    if isinstance(user, ActingFor):
        return ">".join(link.username for link in user.chain)
    return None if user is None or isinstance(user, AnonymousUser) else user.username
