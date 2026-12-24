from __future__ import annotations

from typing import Any


def put_user(request: Any, user: Any) -> None:
    """Make ``user`` what ``user`` and ``auser()`` read, a stand-in's own answers included."""

    async def auser() -> Any:
        return user

    django = getattr(request, "_request", request)
    request.user = user
    django.auser = auser
    for holder in (request, django):
        own = getattr(holder, "__dict__", {})
        own.update({k: v for k, v in (("user", user), ("auser", auser)) if k in own})
