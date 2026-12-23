from __future__ import annotations

import dataclasses
import weakref
from collections.abc import Mapping
from typing import Any, cast

from django.db.models import Model
from django.http import QueryDict
from django_service_specs.authorization.permission_check import PermissionCheck
from django_service_specs.dispatch.dispatch_result import DispatchResult
from django_service_specs.dispatch.present import present
from django_service_specs.specs.selector_spec import SelectorSpec as KernelSelectorSpec
from django_service_specs.types.unset import UNSET
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.settings import api_settings
from rest_framework.versioning import QueryParameterVersioning

from django_spec_rest.dispatch.dispatch_kernel_spec import dispatch_kernel_spec
from django_spec_rest.dispatch.route_context import route_context
from django_spec_rest.service_specs.recording_spec import KernelSpec
from django_spec_rest.views.linked_affordances import linked_affordances
from django_spec_rest.views.utils import (
    layer_output_context,
    view_call_context,
    view_pool_seeds,
    with_output_hooks,
)


def dispatch_selector_for_spec(
    view: Any, spec: KernelSelectorSpec, *, principal: Any = UNSET
) -> Any:
    """The value a kernel selector spec answers for a DRF view's request."""
    return dispatch_kernel_selector(view, spec, principal=principal).value


def dispatch_kernel_selector(
    view: Any, spec: KernelSpec, *, principal: Any = UNSET
) -> DispatchResult:
    """Run a kernel ``spec`` for a selector view's request, the result whole."""
    call_context = view_call_context(view, view.request)
    found = dispatch_kernel_spec(
        _viewed(spec),
        view=view,
        request=view.request,
        principal=principal,
        call_context=call_context,
        query=kernel_query(view, cast(KernelSelectorSpec, spec), view.request, call_context),
        pool_seeds=view_pool_seeds(view),
    )
    if found.kind == "not_found":
        raise NotFound()
    return found


def present_kernel_selection(
    view: Any, spec: KernelSelectorSpec, result: DispatchResult, rows: Any, *, many: bool
) -> Any:
    """``rows`` as the body; hooks layer here, as the default one calls get_serializer_context."""
    if many and not isinstance(rows, list):
        rows = list(rows)
    if spec.presenter is not None or spec.affordances is not None:
        presented = present(
            spec,
            with_output_hooks(
                dataclasses.replace(result, value=rows),
                view,
                extras=lambda: _offered(rows, many=many),
            ),
        )
        return linked_affordances(view, spec, presented, many=many)
    context = layer_output_context(
        view.get_serializer_context(), view, view.request, extras=_offered(rows, many=many)
    )
    return view.get_serializer(rows, many=many, context=context).data


def _offered(rows: Any, *, many: bool) -> dict[str, Any]:
    """The rows a selector's output hooks are offered by name; a list is one evaluated list."""
    if not many:
        return {"instance": rows, "result": rows}
    return {"page": rows, "result": rows}


# The attribute ``dispatch_list_once`` keeps its dispatch in, on the view.
_LIST_DISPATCH = "_spec_rest_list_dispatch"


def dispatch_list_once(view: Any, spec: KernelSelectorSpec) -> DispatchResult:
    """The one dispatch of a ``list``'s spec for ``view``'s request, kept on the view."""
    kept: tuple[Any, DispatchResult] | None = getattr(view, _LIST_DISPATCH, None)
    if kept is not None and kept[0] is view.request:
        return kept[1]
    result = dispatch_kernel_selector(view, spec)
    setattr(view, _LIST_DISPATCH, (view.request, result))
    return result


def present_kernel_list(
    view: Any, spec: KernelSelectorSpec, result: DispatchResult, *, filtered: bool
) -> tuple[Any, bool]:
    """Present a kernel LIST spec's ``result`` for ``view``: the body, and whether it is a page."""
    rows = view.filter_queryset(result.value) if filtered else result.value
    paginate = getattr(view, "paginate_queryset", None)
    page = None if paginate is None else paginate(rows)
    served = rows if page is None else page
    return present_kernel_selection(view, spec, result, served, many=True), page is not None


def present_kernel_row(view: Any, spec: KernelSelectorSpec) -> tuple[Any, Any]:
    """Dispatch a kernel RETRIEVE spec for ``view``: the row found, and its body."""
    result = dispatch_kernel_selector(view, spec)
    if result.value is None:
        return None, None
    return result.value, present_kernel_selection(view, spec, result, result.value, many=False)


class _ViewObjectPermission(PermissionCheck):
    """The view's own ``check_object_permissions``, as a kernel check."""

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return True

    def has_object_permission(
        self,
        principal: Any,
        spec: Any,
        target: Any,
        *,
        call_context: Mapping[str, Any] | None = None,
    ) -> bool:
        # ``None``, a caller outside any dispatch, is refused rather than allowed unasked.
        if call_context is None:
            return False
        if isinstance(target, Model):
            route = route_context(call_context)
            route["view"].check_object_permissions(route["request"], target)
        return True


_VIEW_OBJECT_PERMISSION = _ViewObjectPermission()

_VIEWED: dict[int, tuple[weakref.ref[KernelSpec], KernelSpec]] = {}
"""Each spec's twin carrying the view's object permission, by the spec's identity.

Built once per spec, since ``derive`` re-runs the spec's checks, and keyed and
held as ``recording_spec`` holds its twins: by ``id``, a weak reference to the
spec dropping the entry when the spec dies."""


def _viewed(spec: KernelSpec) -> KernelSpec:
    """``spec`` with the view's object permission first among its ``permissions``."""
    if spec.permissions is None:
        return spec
    key = id(spec)
    cached = _VIEWED.get(key)
    if cached is not None and cached[0]() is spec:
        return cached[1]
    twin = spec.derive(permissions=(_VIEW_OBJECT_PERMISSION, *spec.permissions))
    _VIEWED[key] = (weakref.ref(spec, lambda _dead: _VIEWED.pop(key, None)), twin)
    return twin


def drf_query_keys(view: Any) -> frozenset[str]:
    """The query-string keys DRF's own machinery reads on ``view``, not the spec."""
    keys: set[str] = set()
    if api_settings.URL_FORMAT_OVERRIDE:
        keys.add(api_settings.URL_FORMAT_OVERRIDE)
    readers = [getattr(view, "paginator", None), *getattr(view, "filter_backends", ())]
    versioning = getattr(view, "versioning_class", None)
    if isinstance(versioning, type) and issubclass(versioning, QueryParameterVersioning):
        readers.append(versioning)
    for reader in readers:
        for name in dir(reader):
            value = getattr(reader, name, None) if name.endswith("_param") else None
            if isinstance(value, str) and value:
                keys.add(value)
    return frozenset(keys)


def kernel_query(
    view: Any, spec: KernelSelectorSpec, request: Request, call_context: dict[str, Any]
) -> QueryDict:
    """``request.query_params`` less the keys DRF reads on ``view`` the call does not declare."""
    declared = spec.parameters(call_context=call_context)
    query = request.query_params.copy()
    for key in drf_query_keys(view):
        if declared.get(key) is None:
            query.pop(key, None)
    return query
