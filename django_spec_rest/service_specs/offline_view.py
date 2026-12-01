from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django_service_specs.pool.resolve_callable_kwargs import resolve_callable_kwargs

from django_spec_rest.service_specs.build_offline_context import build_offline_context
from django_spec_rest.types.offline_service_view import OfflineServiceView

_OFFERED = frozenset({"user", "request"})
_CATCH_ALL = (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)


def offline_view(
    *,
    kwargs: Callable[..., Mapping[str, Any]] | None = None,
    action: str | None = None,
) -> Callable[..., OfflineServiceView]:
    """A seed resolver for the stand-in DRF view a spec is asked against off REST.

    A spec written for DRF reads a view: a permission class reads
    ``view.kwargs["club_pk"]`` in ``has_permission``, and a ``kwargs`` provider
    declares ``(view, request)``. Off REST no URLconf captured anything, so the
    server supplies the captures itself. This returns the resolver that builds
    that view once per call, and it is passed unchanged to every tool mount:

        view = offline_view(kwargs=lambda *, request: {"club_pk": request.headers["X-Club"]})

        # django-spec-mcp: a pool seed of the mount
        pool_seeds = PoolSeeds().extend(view=view)

        # django-spec-agents: a call seed of the toolset
        def call_seeds(self, *, ctx, tool_name):
            return {"view": view}

    The resolver declares ``user`` and ``request``, so the kernel hands it the
    principal and the request the call arrived on (``None`` where it arrived on
    none). ``kwargs`` is called with whichever of those two it declares, and
    its answer becomes ``view.kwargs``; with no ``kwargs`` the view's
    ``kwargs`` are empty. The view is
    [`build_offline_context`][django_spec_rest.service_specs.build_offline_context.build_offline_context]'s,
    over the call's request where it is a Django ``HttpRequest`` (so headers
    and the session read as on HTTP), else over an offline one; its
    ``request.user`` is the principal and its ``action`` is ``action``.

    Registered under ``view``, the value is the call's view at every stage: a
    [`DRFPermissionCheck`][django_spec_rest.service_specs.drf_permission_check.DRFPermissionCheck]
    asks its classes against it as it is (its ``kwargs`` are not refilled from
    ``route_reads``), and a provider declaring ``view`` is handed the same
    object. A seed resolver sees no other seed, so ``kwargs`` may declare only
    ``user`` and ``request``.

    Raises:
        ImproperlyConfigured: ``kwargs`` is async, or declares a parameter
            without a default other than ``user`` and ``request``, which no
            call could fill.
    """
    if kwargs is not None:
        _refuse_unfillable(kwargs)

    def resolve(*, user: Any, request: Any = None) -> OfflineServiceView:
        captures = {} if kwargs is None else _captures(kwargs, user, request)
        plain = request if isinstance(request, HttpRequest) else None
        context = build_offline_context(user, http_request=plain, action=action, kwargs=captures)
        return context.view

    return resolve


def _captures(kwargs: Callable[..., Mapping[str, Any]], user: Any, request: Any) -> dict[str, Any]:
    return dict(kwargs(**resolve_callable_kwargs(kwargs, {"user": user, "request": request})))


def _refuse_unfillable(kwargs: Callable[..., Any]) -> None:
    """Refuse a ``kwargs`` callable no call could answer: async, or asking for a missing name."""
    label = getattr(kwargs, "__qualname__", None) or type(kwargs).__name__
    if inspect.iscoroutinefunction(kwargs) or inspect.iscoroutinefunction(type(kwargs).__call__):
        raise ImproperlyConfigured(
            f"offline_view's kwargs ({label}) is async; it is called from a sync seed "
            "resolver and never awaited, so declare it with def."
        )
    unfillable = [
        param.name
        for param in inspect.signature(kwargs).parameters.values()
        if param.kind not in _CATCH_ALL
        and param.default is param.empty
        and (param.kind is param.POSITIONAL_ONLY or param.name not in _OFFERED)
    ]
    if unfillable:
        raise ImproperlyConfigured(
            f"offline_view's kwargs ({label}) requires {unfillable}, which no call fills: "
            "a seed resolver is handed only 'user' and 'request'."
        )
