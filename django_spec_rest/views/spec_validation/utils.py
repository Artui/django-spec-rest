from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django_service_specs.dispatch.check_seeds import check_seeds
from django_service_specs.pool.pool_seeds import PoolSeeds
from django_service_specs.schema.file_output import file_output
from django_service_specs.specs.selector_spec import SelectorSpec as KernelSelectorSpec
from django_service_specs.specs.service_spec import ServiceSpec as KernelServiceSpec

from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from django_spec_rest.types.discriminated_action import DiscriminatedAction
from django_spec_rest.views.spec_validation.refuse_a_stray_variant import (
    _VARIANT,
    refuse_a_stray_variant,
)
from django_spec_rest.views.utils import MountedView


def _required_kw_params(fn: Callable[..., Any]) -> dict[str, inspect.Parameter]:
    """Return the kw-resolvable params of ``fn`` with no default, keyed by name."""
    sig = inspect.signature(fn)
    return {
        name: p
        for name, p in sig.parameters.items()
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        and p.default is inspect.Parameter.empty
    }


def _positional_only(fn: Callable[..., Any]) -> list[str]:
    """The ``fn`` parameters taking a value by position alone, with no default, sorted."""
    return sorted(
        name
        for name, p in inspect.signature(fn).parameters.items()
        if p.kind is inspect.Parameter.POSITIONAL_ONLY and p.default is inspect.Parameter.empty
    )


def _refuse_positional_only(fn: Callable[..., Any], *, label: str, seat: str) -> None:
    """``ImproperlyConfigured`` where ``fn`` takes a parameter ``_positional_only`` names."""
    positional = _positional_only(fn)
    if positional:
        raise ImproperlyConfigured(
            f"{label}: `{seat}` takes parameter(s) {positional} by position only, which the "
            "framework never supplies: it hands every value by keyword. Declare them as "
            "keyword parameters, or give each a default."
        )


# Keys the status pool offers a ``success_status`` callable.
_SUCCESS_STATUS_KEYS = frozenset({"result", "instance", "request", "view"})

# Keys the framework offers a ``response_finalizer`` callable.
_RESPONSE_FINALIZER_KEYS = frozenset({"response", "result", "request", "view", "instance", "data"})


def _validate_success_status(
    success_status: int | Callable[..., int] | None, *, label: str, discriminated: bool = False
) -> None:
    """Reject a ``success_status`` that is neither int/None nor a well-formed callable."""
    if success_status is None or isinstance(success_status, int):
        return
    if not callable(success_status):
        raise ImproperlyConfigured(
            f"{label}: `success_status` must be an int, a callable returning an int, "
            f"or None — got {type(success_status).__name__}."
        )
    _refuse_positional_only(success_status, label=label, seat="success_status")
    if not discriminated:
        refuse_a_stray_variant(success_status, label=label, seat="success_status")
    keys = _SUCCESS_STATUS_KEYS | {_VARIANT} if discriminated else _SUCCESS_STATUS_KEYS
    unknown = set(_required_kw_params(success_status)) - keys
    if unknown:
        raise ImproperlyConfigured(
            f"{label}: `success_status` callable requires parameter(s) "
            f"{sorted(unknown)} the framework can't supply — declare only a subset "
            f"of {sorted(keys)}, and `**kwargs` for the rest."
        )


def _validate_response_finalizer(
    finalizer: Any, *, label: str, discriminated: bool = False
) -> None:
    """Reject a ``response_finalizer`` that isn't a well-formed callable."""
    if finalizer is None:
        return
    if not callable(finalizer):
        raise ImproperlyConfigured(
            f"{label}: `response_finalizer` must be a callable returning a response "
            f"or None — got {type(finalizer).__name__}."
        )
    _refuse_positional_only(finalizer, label=label, seat="response_finalizer")
    if not discriminated:
        refuse_a_stray_variant(finalizer, label=label, seat="response_finalizer")
    keys = _RESPONSE_FINALIZER_KEYS | {_VARIANT} if discriminated else _RESPONSE_FINALIZER_KEYS
    unknown = set(_required_kw_params(finalizer)) - keys
    if unknown:
        raise ImproperlyConfigured(
            f"{label}: `response_finalizer` requires parameter(s) {sorted(unknown)} the "
            f"framework can't supply — declare only a subset of "
            f"{sorted(keys)}, and `**kwargs` for the rest."
        )


def _serves_the_other_kind(view_cls: type | MountedView, spec: Any, served: type) -> str:
    """Why ``view_cls`` refuses ``spec``: a kernel spec of the kind the view does not serve."""
    if isinstance(spec, DiscriminatedAction):
        return (
            f"{view_cls.__name__}.spec is a DiscriminatedAction, which one action of a viewset "
            "dispatches. Put it in action_specs under create, update, partial_update or "
            "destroy, or hand it to @service_action."
        )
    return (
        f"{view_cls.__name__}.spec is a {type(spec).__name__}, but this view serves a "
        f"{served.__name__}. Set the spec on a view of its own kind."
    )


def _check_kernel_seeds(
    spec: KernelServiceSpec | KernelSelectorSpec, *, pool_seeds: PoolSeeds
) -> None:
    """Refuse at ``as_view()`` what the kernel's ``check_seeds`` refuses of ``spec``."""
    validator = spec.validator if isinstance(spec, KernelServiceSpec) else None
    if isinstance(validator, SerializerValidator):
        try:
            validator.parameters()
        except (AttributeError, KeyError):
            return
    check_seeds(spec, pool_seeds=pool_seeds)


def _refuse_a_file_of_many(
    view_cls: type | MountedView, spec: KernelServiceSpec | KernelSelectorSpec
) -> None:
    """Refuse, naming the view, a file the kernel's ``file_output`` says has no answer."""
    try:
        file_output(spec)
    except ImproperlyConfigured as refusal:
        raise ImproperlyConfigured(f"{view_cls.__name__}: {refusal}") from refusal


def _overrides_the_action_hook(view_cls: type | MountedView, chain: str) -> bool:
    """Whether ``view_cls`` defines ``get_<action>_<chain>_kwargs`` for the ``action`` it sets."""
    action = getattr(view_cls, "action", None)
    return isinstance(action, str) and hasattr(view_cls, f"get_{action}_{chain}_kwargs")
