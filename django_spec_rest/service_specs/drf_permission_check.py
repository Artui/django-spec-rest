from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from typing import Any

from django.db.models import Model
from django.http import HttpRequest
from django_service_specs.authorization.permission_check import PermissionCheck
from django_service_specs.types.denial_stage import DenialStage
from rest_framework.permissions import BasePermission
from rest_framework.request import Request

from django_spec_rest.service_specs.build_offline_context import build_offline_context
from django_spec_rest.service_specs.copy_request import copy_request
from django_spec_rest.service_specs.drf_not_authenticated import DRFNotAuthenticated
from django_spec_rest.service_specs.drf_permission_check_denied import DRFPermissionCheckDenied
from django_spec_rest.service_specs.drf_permission_check_not_authenticated import (
    DRFPermissionCheckNotAuthenticated,
)
from django_spec_rest.service_specs.permission_denied import permission_denied
from django_spec_rest.service_specs.put_user import put_user
from django_spec_rest.service_specs.translate_drf_refusals import translate_drf_refusals
from django_spec_rest.service_specs.utils import carried, offline_action
from django_spec_rest.types.offline_context import OfflineContext
from django_spec_rest.types.offline_service_view import OfflineServiceView


class DRFPermissionCheck(PermissionCheck):
    """DRF permission classes asked the kernel's three questions, off HTTP.

    The kernel asks a principal and a spec; a DRF permission class asks a
    request and a view. So each question asks every class in order, a fresh
    instance each time, as a DRF view's ``get_permissions`` does, against the
    request and view the call carries, else the offline pair
    [`build_offline_context`][django_spec_rest.service_specs.build_offline_context.build_offline_context]
    builds for the principal. The first refusal
    raises what DRF's view raises for it,
    [`permission_denied`][django_spec_rest.service_specs.permission_denied.permission_denied]'s
    answer for the request asked, as the kernel's ``PermissionCheckDenied``
    too:
    [`DRFPermissionCheckNotAuthenticated`][django_spec_rest.service_specs.drf_permission_check_not_authenticated.DRFPermissionCheckNotAuthenticated]
    for a caller the request's authenticators did not recognise, else
    [`DRFPermissionCheckDenied`][django_spec_rest.service_specs.drf_permission_check_denied.DRFPermissionCheckDenied]
    with that class's own ``message`` and ``code``, so a client is told what
    a DRF view would have told it; returning ``False`` instead would leave the
    kernel to raise its own class with the generic wording. Each carries this
    check, the spec and the kernel's ``stage``: ``"caller"`` from
    ``has_permission``, ``"target"`` from ``has_object_permission``. A class that
    raises its own refusal is asked inside
    [`translate_drf_refusals`][django_spec_rest.service_specs.translate_drf_refusals.translate_drf_refusals],
    so DRF's ``PermissionDenied`` leaves as that ``DRFNotPermitted`` with the
    class's message and code, and ``NotAuthenticated`` as
    [`DRFNotAuthenticated`][django_spec_rest.service_specs.drf_not_authenticated.DRFNotAuthenticated],
    which DRF still answers 401
    (``tests/service_specs/test_drf_refusals_on_the_kernel_route.py``).

    **The view's ``kwargs`` are filled from the call's arguments before the
    class-level check.** A permission scoping by a route capture reads
    ``view.kwargs["project_pk"]`` in ``has_permission``, and off HTTP there is
    no URLconf to put it there; asked against an empty mapping it would refuse
    every caller it means to admit. Each method opts in to the kernel's
    ``arguments`` channel by declaring the keyword, and the names that go onto
    ``view.kwargs`` are the ones a route would have captured: ``route_reads``,
    the arguments the spec's row lookup reads (``pk`` of an update's instance
    lookup, or of a retrieve). Where a transport asks with no arguments at all
    (``None``), nothing is filled, and the classes decide what an empty route
    means, as they would for a URL that captured nothing.

    **The request and view the call carries come first.** The class-level
    and object-level methods declare ``request`` and ``view``, so a call
    registering either as a seed hands it over, and ``call_context``, so a
    call that puts either in its context does: a transport running the
    kernel's ``dispatch`` carries the request a run arrived on, or a role
    view built for the operation, that way. Each is the seed, else the
    context's entry, and ``None`` in either place is no value. A carried
    view, or DRF ``Request``, is asked as it is where its user is the principal
    asked about, with one exception: a carried
    [`OfflineServiceView`][django_spec_rest.types.offline_service_view.OfflineServiceView],
    such as an [`offline_view`][django_spec_rest.service_specs.offline_view.offline_view]
    seed's, stands for a route no URLconf captured, so the ``route_reads`` its
    ``kwargs`` do not hold are filled from the call's arguments, on a copy. A name
    it holds keeps its value, ``None`` included, and a view of any other class is
    never filled. Where the user is another, as for each
    other link of an
    [`ActingFor`][django_service_specs.authorization.acting_for.ActingFor], the
    classes are asked against copies whose ``request.user`` and
    ``view.request.user`` are that principal, and the live pair is left alone. Where the call
    carries one and not the other, the missing half is the offline pair's,
    built as below, so no class is ever handed ``None`` for a request or a
    view; where it carries neither, the whole offline pair is asked. The
    offline view's ``action`` is the call's context's ``action``, where that
    is a non-empty string, so a class branching on ``view.action`` reads the
    operation's name; a carried view keeps its own. A carried Django
    request that DRF has not wrapped, the request a run arrived on as the
    kernel's call context holds it, is asked as a DRF ``Request`` around a
    copy of it, built as the offline pair is: its ``user`` the principal and
    its query string empty, replacing its own, which is the endpoint's the run
    arrived on. Asked with no arguments at all, nothing is routed and its own
    query string stays.

    **``has_object_permission`` asks only about a model instance**; any other
    target is allowed here, because a DRF class written for a row reads
    attributes off it.

    **``has_scope_permission`` allows.** The kernel asks it of a bulk call's set,
    a collection's rows and a create's ``None``, and DRF has no such question:
    on HTTP, a create and a collection action run the class-level check and no
    object check, and a DRF ``has_object_permission`` handed a ``QuerySet`` or
    ``None`` would raise ``AttributeError`` or decide on the wrong object. The
    class-level check has already run, with the view's ``kwargs`` filled, by
    the time the kernel asks this one.

    No state is kept between questions: the compiled spec holding this check is
    shared by every call and every thread, so each question builds its own
    request and view.
    """

    def __init__(
        self,
        permission_classes: Sequence[type[BasePermission]],
        *,
        route_reads: Sequence[str] = (),
    ) -> None:
        self.permission_classes: tuple[type[BasePermission], ...] = tuple(permission_classes)
        self.route_reads: tuple[str, ...] = tuple(route_reads)

    def has_permission(
        self,
        principal: Any,
        spec: Any,
        *,
        arguments: Mapping[str, Any] | None = None,
        call_context: dict[str, Any] | None = None,
        request: Any = None,
        view: Any = None,
    ) -> bool:
        """Whether every ``has_permission`` admits ``principal``, raising on the first refusal."""
        request, view = self._pair(principal, arguments, call_context, request=request, view=view)
        for permission in self._permissions():
            with translate_drf_refusals():
                admitted = permission.has_permission(request, view)
            if not admitted or request.user != principal:
                self._deny(permission, request, spec, "caller")
        return True

    def has_object_permission(
        self,
        principal: Any,
        spec: Any,
        target: Any,
        *,
        arguments: Mapping[str, Any] | None = None,
        call_context: dict[str, Any] | None = None,
        request: Any = None,
        view: Any = None,
    ) -> bool:
        """Whether every ``has_object_permission`` admits ``principal`` to the ``target``."""
        if not isinstance(target, Model):
            return True
        request, view = self._pair(principal, arguments, call_context, request=request, view=view)
        for permission in self._permissions():
            with translate_drf_refusals():
                admitted = permission.has_object_permission(request, view, target)
            if not admitted or request.user != principal:
                self._deny(permission, request, spec, "target")
        return True

    def has_scope_permission(
        self,
        principal: Any,
        spec: Any,
        scope: Any,
        *,
        arguments: Mapping[str, Any] | None = None,
    ) -> bool:
        """Allows: DRF has no question for a set or a create, as the class docstring says."""
        return True

    def _deny(
        self, permission: BasePermission, request: Any, spec: Any, stage: DenialStage
    ) -> None:
        """Raise ``permission_denied``'s answer as its twin carrying the check, spec and stage."""
        message, code = getattr(permission, "message", None), getattr(permission, "code", None)
        if isinstance(permission_denied(request, message, code), DRFNotAuthenticated):
            raise DRFPermissionCheckNotAuthenticated(check=self, spec=spec, stage=stage)
        raise DRFPermissionCheckDenied(
            check=self, spec=spec, stage=stage, message=message, code=code
        )

    def _permissions(self) -> list[BasePermission]:
        return [permission_class() for permission_class in self.permission_classes]

    def _pair(
        self,
        principal: Any,
        arguments: Mapping[str, Any] | None,
        call_context: Mapping[str, Any] | None,
        *,
        request: Any,
        view: Any,
    ) -> tuple[Any, Any]:
        """The request and view to ask against: the call's, else its offline pair's, as asked of."""
        seeds = {"request": request, "view": view}
        request = carried("request", seeds, call_context)
        view = carried("view", seeds, call_context)
        plain = request if isinstance(request, HttpRequest) else None
        if plain is not None or request is None or view is None:
            offline = self._context(
                principal, arguments, offline_action(call_context), http_request=plain
            )
            request = offline.request if plain is not None or request is None else request
            view = offline.view if view is None else view
        view = self._routed(view, arguments)
        with translate_drf_refusals():
            return _asked_by(principal, request, view)

    def _routed(self, view: Any, arguments: Mapping[str, Any] | None) -> Any:
        """``view``, else a copy of an offline one holding the captures it was missing."""
        if not isinstance(view, OfflineServiceView):
            return view
        captures = self._captures(arguments or {})
        if captures.keys() <= view.kwargs.keys():
            return view
        clone = copy.copy(view)
        object.__setattr__(clone, "kwargs", {**captures, **view.kwargs})
        return clone

    def _captures(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        return {name: arguments[name] for name in self.route_reads if name in arguments}

    def _context(
        self,
        principal: Any,
        arguments: Mapping[str, Any] | None,
        action: str | None,
        *,
        http_request: HttpRequest | None,
    ) -> OfflineContext:
        if arguments is None:
            return build_offline_context(principal, action=action, http_request=http_request)
        return build_offline_context(
            principal,
            action=action,
            http_request=http_request,
            kwargs=self._captures(arguments),
            query_params={},
        )


def _asked_by(principal: Any, request: Any, view: Any) -> tuple[Any, Any]:
    """``request`` and ``view`` as ``principal`` made the call: copies, where it did not."""
    asked = _request_as(principal, request)
    carried = getattr(view, "request", None)
    if carried is None:
        return asked, view
    seen = asked if carried is request else _request_as(principal, carried)
    if seen is carried:
        return asked, view
    clone = copy.copy(view)
    object.__setattr__(clone, "request", seen)
    return asked, clone


def _request_as(principal: Any, request: Any) -> Any:
    """``request``, else its copy never authenticated (TestAViewThatPutsTheUserThereItself)."""
    if getattr(request, "user", None) == principal:
        return request
    if isinstance(request, HttpRequest):
        clone: Any = _django_copy(request)
    elif isinstance(request, Request):
        clone = copy_request(request)
        clone._request = _django_copy(request._request)
        _read_through(clone, request, "data", ("_data", "_files", "_full_data"))
        if not hasattr(clone, "_auth"):
            clone._auth = None
        if not hasattr(clone, "_authenticator"):
            clone._authenticator, clone.authenticators = None, ()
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
        for key in kept:
            setattr(clone, key, getattr(live, key))

    loader = "_load_data_and_files" if name == "data" else "_load_post_and_files"
    setattr(clone, loader, load)
