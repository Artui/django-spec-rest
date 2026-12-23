from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django.http import QueryDict
from django.utils.datastructures import MultiValueDict
from django_service_specs.flat.flat_arguments import flat_arguments
from django_service_specs.parameters.parameters import Parameters
from django_service_specs.pool.pool_seeds import DEFAULT_POOL_SEEDS, PoolSeeds
from django_service_specs.pool.provider_keys import provider_keys
from django_service_specs.sources.check_sources import check_sources
from django_service_specs.sources.merge_sources import merge_sources
from django_service_specs.specs.selector_spec import SelectorSpec as KernelSelectorSpec
from django_service_specs.specs.server_owned_keys import server_owned_keys
from django_service_specs.specs.service_spec import ServiceSpec as KernelServiceSpec
from django_service_specs.types.dispatch_error import DispatchError
from django_service_specs.types.transport_key import TRANSPORT_KEY
from rest_framework.request import Request

from django_spec_rest.service_specs.recording_spec import KernelSpec
from django_spec_rest.service_specs.seed_named_fields import seed_named_fields
from django_spec_rest.service_specs.serializer_validator import BOUND, SerializerValidator
from django_spec_rest.service_specs.utils import (
    edge_call_state,
    read_form_spellings,
    write_form_value,
)

MOUNT_NAMES = BOUND | {"action", TRANSPORT_KEY}
"""The names this mount reads itself, which no parameter or field may take: the serializer the
spec's Validator binds, and the call context's ``action`` and ``transport``."""


def kernel_arguments(
    spec: KernelSpec,
    *,
    view: Any,
    request: Request,
    input_data: Mapping[str, Any] | None = None,
    query: QueryDict | None = None,
    pool_seeds: PoolSeeds = DEFAULT_POOL_SEEDS,
) -> tuple[dict[str, Any], tuple[Any, Any] | None]:
    """The arguments a request makes for ``spec``, and the body its serializer binds, if any."""
    call_context = edge_call_state().call_context
    parameters: Parameters = spec.parameters(call_context=call_context)
    route = getattr(view, "kwargs", None) or {}
    server = dict(input_data or {})
    owned = server_owned_keys(spec, pool_seeds=pool_seeds, call_context=call_context) | set(server)
    check_sources(
        spec, captures=route, server_owned=owned, reserved=MOUNT_NAMES, call_context=call_context
    )

    def merged(sent: Mapping[str, Any], *, flat: bool = True) -> dict[str, Any]:
        return merge_sources(
            spec, route=route, sent=sent, server_owned=owned, flat=flat, call_context=call_context
        )

    if isinstance(spec, KernelSelectorSpec):
        return merged(
            flat_arguments(parameters, request.query_params if query is None else query)
        ), None
    body: Any = request.data
    if spec.many:
        if server and isinstance(body, list):
            body = [{**row, **server} if isinstance(row, Mapping) else row for row in body]
        return {spec.many_argument: body, **merged({})}, None
    reads = _target_reads(spec, call_context)
    scope = merged(
        {
            name: value
            for name, value in flat_arguments(reads, request.query_params).items()
            if name in reads.names()
        }
    )
    if isinstance(body, MultiValueDict):
        flat = flat_arguments(parameters, body)
        if isinstance(spec.validator, SerializerValidator):
            flat = read_form_spellings(spec.validator, body, flat, call_context=call_context)
        sent = {**_unscoped(merged(_checked_boxes(parameters, flat)), reads), **scope}
    elif isinstance(body, Mapping):
        sent = {**_unscoped(merged(body, flat=False), reads), **scope}
    else:
        raise DispatchError(f"The body must be an object; got {type(body).__name__}.")
    sent.update(server)
    validator = spec.validator
    if not isinstance(validator, SerializerValidator):
        return sent, None
    seeded = seed_named_fields(validator, call_context=call_context)
    fields = validator.parameters(call_context=call_context).names() | seeded
    keys = provider_keys(spec.input_data)
    owned = fields.intersection(keys.filled) if keys is not None else frozenset[str]()
    put = {name: sent[name] for name in fields.intersection(server).difference(owned)}
    arguments = {name: value for name, value in sent.items() if name not in seeded}
    return arguments, (validator, _validator_body(body, put, owned))


def _validator_body(body: Any, put: Mapping[str, Any], dropped: frozenset[str]) -> Any:
    """The body the spec's ``SerializerValidator`` binds: the caller's, with the edge's keys."""
    if not put and not dropped.intersection(body):
        return body
    held = body.copy() if isinstance(body, MultiValueDict) else dict(body)
    for name in dropped:
        held.pop(name, None)
    for name, value in put.items():
        if isinstance(held, QueryDict):
            write_form_value(held, name, value)
        else:
            held[name] = value
    return held


def _target_reads(spec: KernelServiceSpec, call_context: dict[str, Any] | None) -> Parameters:
    """What ``spec``'s target lookup takes for this call: its reads and filters, if it has one."""
    target = spec.target_selector_spec()
    if target is None:
        return Parameters()
    return target.parameters(call_context=call_context)


def _checked_boxes(parameters: Parameters, flat: Mapping[str, Any]) -> dict[str, Any]:
    """A form body's flat values, with a checked checkbox's ``"on"`` read as ``True``."""
    read: dict[str, Any] = {}
    for name, value in flat.items():
        param = parameters.get(name)
        if param is None:
            read[name] = value
        elif param.type == "boolean":
            read[name] = True if value == "on" else value
        elif param.items == "boolean":
            read[name] = [True if element == "on" else element for element in value]
        else:
            read[name] = value
    return read


def _unscoped(sent: Mapping[str, Any], reads: Parameters) -> dict[str, Any]:
    """What the body sent, less a key named like one of the target lookup's ``reads``."""
    return {name: value for name, value in sent.items() if name not in reads.names()}
