from __future__ import annotations

from django.core.exceptions import ImproperlyConfigured
from django_service_specs.pool.pool_seeds import PoolSeeds
from django_service_specs.specs.selector_spec import SelectorSpec as KernelSelectorSpec
from django_service_specs.specs.service_spec import ServiceSpec as KernelServiceSpec
from django_service_specs.types.selector_kind import SelectorKind

from django_spec_rest.views.spec_validation.utils import (
    _check_kernel_seeds,
    _overrides_the_action_hook,
    _refuse_a_file_of_many,
    _serves_the_other_kind,
)
from django_spec_rest.views.spec_validation.validate_filter_set_no_backend_conflict import (
    validate_filter_set_no_backend_conflict,
)
from django_spec_rest.views.utils import MountedView


def _validate_selector_kind(
    spec: KernelSelectorSpec,
    *,
    label: str,
    expected_kind: SelectorKind,
) -> None:
    """Reject a spec whose ``kind`` is not the one its mount point is shaped for."""
    if spec.kind is not expected_kind:
        raise ImproperlyConfigured(
            f"{label}: spec.kind is {spec.kind!r} but this mount point "
            f"expects {expected_kind!r}. Construct the spec with "
            f"kind={expected_kind!r} or move it to the matching view."
        )


def _refuse_selector_hooks(view_cls: type | MountedView) -> None:
    """Refuse a selector view's ``get_selector_kwargs`` hooks beside a kernel spec."""
    action = getattr(view_cls, "action", None)
    for hook, overridden in (
        ("get_selector_kwargs", hasattr(view_cls, "get_selector_kwargs")),
        (f"get_{action}_selector_kwargs", _overrides_the_action_hook(view_cls, "selector")),
    ):
        if overridden:
            raise ImproperlyConfigured(
                f"{view_cls.__name__} overrides {hook}, which never reaches a kernel spec: "
                "its keywords are its own providers'. Return those keys from the spec's "
                "kwargs provider (SelectorSpec(kwargs=...)), which may declare the request "
                "and the view."
            )


def validate_selector_view_spec(
    view_cls: type | MountedView,
    *,
    expected_kind: SelectorKind,
    pool_seeds: PoolSeeds,
) -> None:
    """Validate ``view_cls.spec`` on a standalone selector view."""
    spec: KernelSelectorSpec | KernelServiceSpec | None = getattr(view_cls, "spec", None)
    if spec is None:
        return
    label = f"{view_cls.__name__}.spec"
    if not isinstance(spec, KernelSelectorSpec):
        raise ImproperlyConfigured(_serves_the_other_kind(view_cls, spec, KernelSelectorSpec))
    _validate_selector_kind(spec, label=label, expected_kind=expected_kind)
    _refuse_a_file_of_many(view_cls, spec)
    _refuse_selector_hooks(view_cls)
    _check_kernel_seeds(spec, pool_seeds=pool_seeds)
    if expected_kind is SelectorKind.LIST:
        validate_filter_set_no_backend_conflict(view_cls, spec, label=label)
