from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from django_spec_rest.service_specs.offline_view import offline_view
from django_spec_rest.service_specs.utils import offline_action
from django_spec_rest.types.offline_service_view import OfflineServiceView

_KEPT = "_django_spec_rest_offline_pairs"


def offline_pair(
    *,
    kwargs: Callable[..., Mapping[str, Any]] | None = None,
    action: str | None = None,
) -> dict[str, Callable[..., Any]]:
    """Seed resolvers for ``request`` and ``view`` that share one stand-in per call.

    [`offline_view`][django_spec_rest.service_specs.offline_view.offline_view]
    seeds the view alone. A ``request`` seed written beside it is another
    object, since a resolver sees no other seed, so what a permission sets on
    ``request`` is missing from ``view.request``. These two resolvers hand out
    one build, so ``request is view.request``, as in a DRF view:

        PAIR = offline_pair(kwargs=club)

        # django-spec-mcp: pool seeds of the mount
        pool_seeds = PoolSeeds().extend(**PAIR)

        # django-spec-agents: call seeds of the toolset
        def call_seeds(self, *, ctx, tool_name):
            return PAIR

    ``kwargs`` and ``action`` are ``offline_view``'s, and are refused as it
    refuses them. The view is the one it builds, and the request is that
    view's: a DRF ``Request`` over a copy of the call's, in place of the
    Django one a callable declaring ``request`` is handed otherwise.

    **A call is its** ``call_context`` **dict**, by identity, as the kernel
    binds a call's seeds to one. The pair is kept in that dict under a private
    key, so every pool of the call reads one pair, ``kwargs`` is asked once,
    and the pair goes when the dict does. A copy of the dict is another call,
    and so is the same dict under another principal, request or action. Hand
    each call a dict of its own, as both mounts do: two calls given the same
    dict and the same principal read one pair. A resolver called with no
    ``call_context`` builds its own.

    Raises:
        ImproperlyConfigured: ``kwargs`` is async, or declares a parameter
            without a default other than ``user`` and ``request``.
    """
    build = offline_view(kwargs=kwargs, action=action)

    def view(
        *, user: Any, request: Any = None, call_context: dict[str, Any] | None = None
    ) -> OfflineServiceView:
        if call_context is None:
            return build(user=user, request=request)
        views = _views_of(call_context)
        key = (build, id(user), id(request), offline_action(call_context))
        if key not in views:
            made = build(user=user, request=request, call_context=call_context)
            views.setdefault(key, _Made(made, user, request))
        return views[key].view

    def request_of_view(
        *, user: Any, request: Any = None, call_context: dict[str, Any] | None = None
    ) -> Any:
        return view(user=user, request=request, call_context=call_context).request

    return {"request": request_of_view, "view": view}


@dataclass(frozen=True, eq=False)
class _Made:
    """A view, holding the principal and request whose ids key it, so neither id is reused."""

    view: OfflineServiceView
    user: Any
    request: Any


@dataclass(frozen=True, eq=False)
class _Kept:
    """One call's views. Copying the context copies this too, so it names the dict it is for."""

    call_context: dict[str, Any]
    views: dict[tuple[Any, ...], _Made] = field(default_factory=dict)


def _views_of(call_context: dict[str, Any]) -> dict[tuple[Any, ...], _Made]:
    kept = call_context.setdefault(_KEPT, _Kept(call_context))
    if kept.call_context is not call_context:
        kept = call_context[_KEPT] = _Kept(call_context)
    return kept.views
