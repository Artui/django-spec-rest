from __future__ import annotations

from django.core.exceptions import ImproperlyConfigured
from django_service_specs.pool.pool_seeds import PoolSeeds
from django_service_specs.specs.selector_spec import SelectorSpec as KernelSelectorSpec
from django_service_specs.specs.service_spec import ServiceSpec as KernelServiceSpec

from django_spec_rest.views.mutation.mutation_flow_mixin import MutationFlowMixin
from django_spec_rest.views.spec_validation.is_overridden import is_overridden
from django_spec_rest.views.spec_validation.utils import (
    _check_kernel_seeds,
    _overrides_the_action_hook,
    _refuse_a_file_of_many,
    _serves_the_other_kind,
    _validate_response_finalizer,
    _validate_success_status,
)
from django_spec_rest.views.utils import MountedView


def validate_mutation_view_spec(
    view_cls: type | MountedView,
    *,
    has_instance: bool,
    pool_seeds: PoolSeeds,
    discriminated: bool = False,
) -> None:
    """Validate ``view_cls.spec`` on a standalone mutation view."""
    spec: KernelServiceSpec | KernelSelectorSpec | None = getattr(view_cls, "spec", None)
    if spec is None:
        return
    if not isinstance(spec, KernelServiceSpec):
        raise ImproperlyConfigured(_serves_the_other_kind(view_cls, spec, KernelServiceSpec))
    hooked = is_overridden(view_cls, MutationFlowMixin, "get_service_kwargs")
    _validate_success_status(
        getattr(view_cls, "success_status", None),
        label=view_cls.__name__,
        discriminated=discriminated,
    )
    _validate_response_finalizer(
        getattr(view_cls, "response_finalizer", None),
        label=view_cls.__name__,
        discriminated=discriminated,
    )
    _refuse_a_detail_spec_with_no_target(view_cls, spec, has_instance=has_instance)
    _refuse_a_file_of_many(view_cls, spec)
    if not (hooked or _overrides_the_action_hook(view_cls, "service")):
        try:
            _check_kernel_seeds(spec, pool_seeds=pool_seeds)
        except ImproperlyConfigured as refusal:
            if not discriminated:
                raise
            raise ImproperlyConfigured(f"{view_cls.__name__}: {refusal}") from refusal


def _refuse_a_detail_spec_with_no_target(
    view_cls: type | MountedView, spec: KernelServiceSpec, *, has_instance: bool
) -> None:
    """Refuse an update or delete view's kernel spec that names nothing for it to act on."""
    if has_instance and not spec.many and spec.target_selector_spec() is None:
        raise ImproperlyConfigured(
            f"{view_cls.__name__}.spec declares no target selector, so it would act on no "
            "row: a kernel spec's target is its own lookup's, and the view's get_object() is "
            "never asked for one. Set instance_selector_spec to the row it acts on, "
            "collection_selector_spec to a set, or many=True for a list body."
        )
