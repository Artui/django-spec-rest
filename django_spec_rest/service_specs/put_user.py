from __future__ import annotations

from typing import Any


def put_user(request: Any, user: Any) -> None:
    """Make ``user`` what ``request.user`` reads, and ``request.auser()`` where Django has one."""

    async def auser() -> Any:
        return user

    request.user = user
    getattr(request, "_request", request).auser = auser
