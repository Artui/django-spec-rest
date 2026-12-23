from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from django.http import QueryDict
from django.utils.datastructures import MultiValueDict
from django_service_specs.dispatch.call_seeds import CallSeeds
from django_service_specs.dispatch.check_call import check_call
from django_service_specs.dispatch.dispatch import dispatch
from django_service_specs.dispatch.dispatch_result import DispatchResult
from django_service_specs.dispatch.grant import Grant
from django_service_specs.dispatch.resolve_target import resolve_target
from django_service_specs.dispatch.resolved_target import ResolvedTarget
from django_service_specs.parameters.invalid_arguments import InvalidArguments
from django_service_specs.pool.pool_seeds import DEFAULT_POOL_SEEDS, PoolSeeds
from django_service_specs.pool.provider_keys import provider_keys
from django_service_specs.specs.service_spec import ServiceSpec as KernelServiceSpec
from django_service_specs.types.dispatch_error import DispatchError
from django_service_specs.types.impersonating import Impersonating
from django_service_specs.types.unknown_arguments import UnknownArguments
from django_service_specs.types.unset import UNSET
from django_service_specs.validation.validator_parameters import validator_parameters
from rest_framework.request import Request

from django_spec_rest.dispatch.answering_refusals import answering_refusals
from django_spec_rest.dispatch.judge_without_arguments import judge_without_arguments
from django_spec_rest.dispatch.kernel_arguments import kernel_arguments
from django_spec_rest.dispatch.refused_call import RefusedCall
from django_spec_rest.service_specs.recording_spec import KernelSpec, recording_spec
from django_spec_rest.service_specs.register_drf_row_errors import register_drf_row_errors
from django_spec_rest.service_specs.request_principal import request_principal
from django_spec_rest.service_specs.seed_named_fields import seed_named_fields
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from django_spec_rest.service_specs.utils import (
    EDGE_CALL,
    SERIALIZER_CONTEXT_SEED,
    EdgeCallState,
    edge_call_state,
    seen_as,
    serializer_context,
    without_route_echoes,
)
from django_spec_rest.settings import lenient_json_body
from django_spec_rest.types.view_hooks import ViewHooks

# This package has no ``AppConfig`` to register from, and the edge is where a
# nested write's DRF row refusals first need the kernel to know them. Idempotent.
register_drf_row_errors()

UNKNOWN_ARGUMENTS = UnknownArguments.IGNORE
"""What the kernel route does with an argument the spec declares no parameter for.

``IGNORE``: an undeclared body or query key is dropped unseen, as DRF drops a
key no serializer field declares, so a client sending
a whole row back (its ``id`` beside the fields it may write) is not refused.
The kernel's own default is ``REJECT``, a ``400`` "Unknown argument.", and it
stays the answer where a caller asks for it. Both cores pass this one value
(test_an_undeclared_body_key_is_dropped_by_default)."""


def dispatch_kernel_spec(
    spec: KernelSpec,
    *,
    view: Any,
    request: Request,
    call_context: dict[str, Any],
    principal: Any = UNSET,
    target: Any = UNSET,
    view_hooks: ViewHooks | None = None,
    on_target: Callable[[Any], None] | None = None,
    query: QueryDict | None = None,
    pool_seeds: PoolSeeds = DEFAULT_POOL_SEEDS,
) -> DispatchResult:
    """Run a kernel ``spec`` for ``request`` through the kernel's ``dispatch``."""
    hooks = view_hooks if view_hooks is not None else ViewHooks()
    with answering_refusals(request) as refused:
        principal = request_principal(request, principal, view=view)
        state = _edge_state(
            spec,
            view=view,
            request=request,
            principal=principal,
            hooks=hooks,
            call_context=call_context,
        )
        token = EDGE_CALL.set(state)
        try:
            dispatched, extra_kwargs, arguments, state.validator_input = _read_call(
                spec,
                view=view,
                request=request,
                principal=principal,
                hooks=hooks,
                query=query,
                refused=refused,
                pool_seeds=pool_seeds,
            )
            grant, seeds = _admitted(
                dispatched,
                principal=principal,
                arguments=arguments,
                call_context=call_context,
                pool_seeds=pool_seeds,
            )
            found = _resolved(
                dispatched,
                principal=principal,
                arguments=arguments,
                call_context=call_context,
                target=target,
                on_target=on_target,
                pool_seeds=pool_seeds,
                grant=grant,
                seeds=seeds,
            )
            if isinstance(found, DispatchResult):
                return found
            result = dispatch(
                dispatched,
                principal=principal,
                arguments=arguments,
                grant=found[1],
                seeds=found.seeds if isinstance(found, ResolvedTarget) else seeds,
                pool_seeds=pool_seeds,
                unknown_arguments=UNKNOWN_ARGUMENTS,
                progress=hooks.progress,
                target=found[0],
                extra_kwargs=extra_kwargs,
                call_context=call_context,
            )
            return _with_output_layers(result, hooks, route=call_context)
        finally:
            EDGE_CALL.reset(token)


def _read_call(
    spec: KernelSpec,
    *,
    view: Any,
    request: Request,
    principal: Any,
    hooks: ViewHooks,
    query: QueryDict | None,
    refused: RefusedCall,
    pool_seeds: PoolSeeds,
) -> tuple[KernelSpec, dict[str, Any], dict[str, Any], tuple[Any, Any] | None]:
    """The spec to dispatch, the overlay, the arguments and the held body of one call."""
    form_body = _is_form_body(
        spec, request=request, principal=principal, refused=refused, pool_seeds=pool_seeds
    )
    extra_kwargs, pinned, server = _overlay(spec, hooks)
    edge_call_state().author_values = extra_kwargs
    dispatched = recording_spec(spec, lenient=form_body or _lenient_json_body(view))
    refused.spec = dispatched
    state = edge_call_state()
    state.validator = getattr(dispatched, "validator", None)
    if isinstance(state.validator, SerializerValidator):
        state.describing = (*state.describing, state.validator)
    try:
        arguments, held = kernel_arguments(
            dispatched,
            view=view,
            request=request,
            input_data=server,
            query=query,
            pool_seeds=pool_seeds,
        )
    except DispatchError:
        judge_without_arguments(
            dispatched,
            principal=principal,
            call_context=state.call_context,
            pool_seeds=pool_seeds,
        )
        raise
    if held is not None:
        state.server_values = dict(server)
        state.author_keys = {name: name for name in pinned}
        keys = provider_keys(spec.kwargs) if isinstance(spec, KernelServiceSpec) else None
        fields = held[0].parameters(call_context=state.call_context).names()
        state.provider_owned = keys.filled - fields if keys is not None else frozenset()
    return dispatched, extra_kwargs, arguments, held


def _lenient_json_body(view: Any) -> bool:
    """Whether ``view``'s serializer alone answers a JSON body: its word, else the project's."""
    own = getattr(view, "lenient_json_body", None)
    return lenient_json_body() if own is None else own


def _is_form_body(
    spec: KernelSpec,
    *,
    request: Request,
    principal: Any,
    refused: RefusedCall,
    pool_seeds: PoolSeeds,
) -> bool:
    """Whether DRF parsed the request's body as a form: the call's first read of it."""
    try:
        return isinstance(request.data, MultiValueDict)
    except Exception:
        refused.spec = spec
        judge_without_arguments(
            spec,
            principal=principal,
            call_context=edge_call_state().call_context,
            pool_seeds=pool_seeds,
        )
        raise


def _edge_state(
    spec: KernelSpec,
    *,
    view: Any,
    request: Request,
    principal: Any,
    hooks: ViewHooks,
    call_context: dict[str, Any],
) -> EdgeCallState:
    """The edge's state for one call of ``spec``, set before anything describes its serializer."""
    seen = seen_as(principal)
    impersonator = principal.actor if isinstance(principal, Impersonating) else None
    validator = spec.validator if isinstance(spec, KernelServiceSpec) else None
    provider = validator.serializer_context if isinstance(validator, SerializerValidator) else None
    ambient = {"request": request, "view": view, "impersonator": impersonator}

    def describe_context() -> dict[str, Any]:
        return serializer_context(
            seen,
            ambient,
            None,
            view_layers=hooks.input_serializer_context,
            provider=provider,
            describing=True,
            call_context=call_context,
        )

    return EdgeCallState(
        call_context=call_context,
        view_hooks=hooks,
        principal=seen,
        describing=(validator,) if isinstance(validator, SerializerValidator) else (),
        describe_context=describe_context,
    )


def _overlay(
    spec: KernelSpec, hooks: ViewHooks
) -> tuple[dict[str, Any], frozenset[str], dict[str, Any]]:
    """``extra_kwargs`` for ``dispatch``'s overlay, the keys pinned out, the server's input."""
    overlay = dict(hooks.extra_kwargs or {})
    call_context = edge_call_state().call_context
    names = spec.parameters(call_context=call_context).names()
    if isinstance(spec, KernelServiceSpec) and spec.validator is not None:
        validator = spec.validator
        rows = validator_parameters(validator, call_context=call_context)
        names = names | rows.names() | seed_named_fields(validator, call_context=call_context)
    pinned = {key: overlay.pop(key) for key in names.intersection(overlay)}
    return overlay, frozenset(pinned), {**pinned, **(hooks.input_data or {})}


def _admitted(
    spec: KernelSpec,
    *,
    principal: Any,
    arguments: Mapping[str, Any],
    call_context: dict[str, Any],
    pool_seeds: PoolSeeds,
) -> tuple[Grant | None, CallSeeds | None]:
    """Ask ``spec``'s class-level checks of the call before its arguments' shape is told."""
    try:
        checked = check_call(
            spec,
            principal=principal,
            arguments=arguments,
            pool_seeds=pool_seeds,
            unknown_arguments=UNKNOWN_ARGUMENTS,
            call_context=call_context,
        )
    except InvalidArguments as refusal:
        if not refusal.after_authorize:
            judge_without_arguments(
                spec, principal=principal, call_context=call_context, pool_seeds=pool_seeds
            )
        return None, None
    return checked[1], checked.seeds


def _resolved(
    spec: KernelSpec,
    *,
    principal: Any,
    arguments: Mapping[str, Any],
    call_context: dict[str, Any],
    target: Any,
    on_target: Callable[[Any], None] | None,
    pool_seeds: PoolSeeds,
    grant: Grant | None,
    seeds: CallSeeds | None,
) -> ResolvedTarget | tuple[Any, Grant | None] | DispatchResult:
    """The target and grant ``dispatch`` takes for ``spec``, or a missing row's answer."""
    if (
        on_target is None
        or target is not UNSET
        or not isinstance(spec, KernelServiceSpec)
        or spec.target_selector_spec() is None
    ):
        return target, grant
    found = resolve_target(
        spec,
        principal=principal,
        arguments=arguments,
        grant=grant,
        call_context=call_context,
        pool_seeds=pool_seeds,
        seeds=seeds,
    )
    if isinstance(found, DispatchResult):
        return found
    on_target(found[0])
    return found


def _with_output_layers(
    result: DispatchResult, hooks: ViewHooks, *, route: Mapping[str, Any]
) -> DispatchResult:
    """``result`` carrying the view's output serializer context layers, for its presenter."""
    layers = hooks.output_serializer_context
    if result.context is None or layers is None:
        return result
    kept = dataclasses.replace(
        hooks, output_serializer_context=lambda value: without_route_echoes(layers(value), route)
    )
    ambient = MappingProxyType({**result.context.ambient, SERIALIZER_CONTEXT_SEED: kept})
    return dataclasses.replace(result, context=dataclasses.replace(result.context, ambient=ambient))
