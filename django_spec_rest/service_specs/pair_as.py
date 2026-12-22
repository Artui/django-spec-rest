from __future__ import annotations

import copy
from collections.abc import Sequence
from typing import Any

from django.http import HttpRequest
from rest_framework.request import Request

from django_spec_rest.service_specs.copy_request import copy_request
from django_spec_rest.service_specs.put_user import put_user


def pair_as(principal: Any, request: Any, view: Any) -> tuple[Any, Any]:
    """``request`` and ``view`` as ``principal`` made the call: copies, where it did not."""
    asked = _request_as(principal, request)
    carried = getattr(view, "request", None)
    if carried is None:
        return asked, view
    seen = asked if carried is request else _request_as(principal, carried)
    if seen is carried:
        return asked, view
    clone = copy.copy(view)
    object.__setattr__(clone, "request", seen)  # A stand-in view is a frozen dataclass.
    return asked, clone


def _request_as(principal: Any, request: Any) -> Any:
    """``request`` where its user is ``principal``, else a copy whose user is."""
    if getattr(request, "user", None) == principal:
        return request
    if isinstance(request, HttpRequest):
        clone: Any = _django_copy(request)
    elif isinstance(request, Request):
        clone = copy_request(request)
        clone._request = _django_copy(request._request)
        _read_through(clone, request, "data", ("_data", "_files", "_full_data"))
    else:
        clone = copy.copy(request)
    put_user(clone, principal)
    return clone


def _django_copy(request: HttpRequest) -> Any:
    """A copy that never drains the stream the live ``request`` has yet to read its body from."""
    clone: Any = copy_request(request)
    clone._read_started = True
    _read_through(clone, request, "FILES", ("_post", "_files"))
    return clone


def _read_through(clone: Any, live: Any, name: str, kept: Sequence[str]) -> None:
    """Have ``clone`` parse the body by reading ``live``'s ``name``, so it is read once."""

    def load() -> None:
        getattr(live, name)
        vars(clone).update({key: vars(live)[key] for key in kept})

    loader = "_load_data_and_files" if name == "data" else "_load_post_and_files"
    setattr(clone, loader, load)
