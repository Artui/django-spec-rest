from __future__ import annotations

import copy
from typing import Any


class StandIn:
    """``target`` answering ``answers`` as its own, and passing every write through to it.

    The shape of the request django-spec-agents hands a check for a run acting as someone."""

    def __init__(self, target: Any, **answers: Any) -> None:
        self.__dict__.update(answers, _stood_in_for=target)

    @property
    def __class__(self) -> type:
        return type(self._stood_in_for)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stood_in_for, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._stood_in_for, name, value)

    def __copy__(self) -> StandIn:
        answers = dict(self.__dict__)
        return StandIn(copy.copy(answers.pop("_stood_in_for")), **answers)


def standing_in(request: Any, user: Any) -> Any:
    """``request`` read as ``user``'s, by ``user`` and by ``auser()``."""

    async def auser() -> Any:
        return user

    return StandIn(request, user=user, auser=auser)
