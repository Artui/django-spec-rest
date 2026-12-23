from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from django.http import HttpResponseBase
from django_service_specs.pool.pool_seeds import DEFAULT_POOL_SEEDS
from django_service_specs.specs.service_spec import ServiceSpec as KernelServiceSpec
from rest_framework import status as drf_status
from rest_framework.decorators import action
from rest_framework.request import Request

from django_spec_rest.types.discriminated_action import DiscriminatedAction
from django_spec_rest.views.mutation.map_service_error import (
    _AdditionalInputAPIException,
)
from django_spec_rest.views.mutation.utils import (
    dispatch_discriminated_action,
    dispatch_mutation_for_spec,
    resolve_mutation_instance,
    restore_schema_when_handled,
)
from django_spec_rest.views.spec_validation.validate_discriminated_action import (
    validate_discriminated_action,
)
from django_spec_rest.views.spec_validation.validate_mutation_view_spec import (
    validate_mutation_view_spec,
)


def _validate_kernel_spec(
    spec: KernelServiceSpec,
    *,
    label: str,
    detail: bool,
    success_status: int | Callable[..., int] | None,
    response_finalizer: Callable[..., HttpResponseBase | None] | None,
    discriminated: bool = False,
) -> None:
    """Ask a kernel spec what a standalone mutation view asks of its own, with no view."""
    probe = type(
        label,
        (),
        {
            "spec": spec,
            "success_status": success_status,
            "response_finalizer": response_finalizer,
        },
    )
    validate_mutation_view_spec(
        probe, has_instance=detail, pool_seeds=DEFAULT_POOL_SEEDS, discriminated=discriminated
    )


def _validate_discriminated(
    action: DiscriminatedAction,
    *,
    label: str,
    detail: bool,
    success_status: int | Callable[..., int] | None,
    response_finalizer: Callable[..., HttpResponseBase | None] | None,
) -> None:
    """Ask a ``DiscriminatedAction`` its own shape, then each variant as a plain spec, ``[key]``."""
    validate_discriminated_action(action, label=label)
    for key, variant in action.specs.items():
        _validate_kernel_spec(
            variant,
            label=f"{label}[{key!r}]",
            detail=detail,
            success_status=success_status,
            response_finalizer=response_finalizer,
            discriminated=True,
        )


def service_action(
    spec: KernelServiceSpec | DiscriminatedAction,
    *,
    detail: bool = False,
    methods: list[str] | None = None,
    url_path: str | None = None,
    url_name: str | None = None,
    success_status: int | Callable[..., int] | None = None,
    response_finalizer: Callable[..., HttpResponseBase | None] | None = None,
    **action_kwargs: Any,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Wrap a viewset method as a service-backed custom action.

    The decorated method's body is *not* executed — the decorator supplies
    the handler. The method exists so that ``@service_action`` can attach
    DRF ``@action`` metadata and pick up the action name from ``__name__``.

    Pass a [`ServiceSpec`][django_service_specs.specs.service_spec.ServiceSpec]
    for the service wiring. ``detail``, ``methods``, ``url_path``, ``url_name``,
    and any extra ``**action_kwargs`` are forwarded to DRF's ``@action``, a
    ``lenient_json_body`` among them, which outranks the viewset's for this
    action (test_a_service_action_may_declare_its_own).

    The spec runs through the kernel's own ``dispatch``, as on the standalone
    mutation views: its ``permissions`` are asked there, after the view's own
    classes, a detail action's row is its own target selector's (never
    ``get_object()``), and the answer is its presenter's. The spec runs as
    declared: a ``PATCH`` here is validated whole, and documented so, unless the
    spec declares ``partial``, which is the way to a partial call
    (test_decorated_patch).

    ``success_status`` and ``response_finalizer`` are this action's answer, in
    the shapes the viewset's take (``MutationFlowMixin``), and outrank the
    viewset's, an ``as_view()`` keyword included. Left ``None``, the action
    answers with the viewset's, else ``200``. They are asked at decoration what
    a standalone view's are, and a viewset defining a
    ``get_<action>_success_status`` or ``get_<action>_response_finalizer``
    hook beside one is refused at ``as_view()``: one action, one answer
    (test_per_action_answers). The refusal is this package's viewsets'
    ``as_view()``; on a viewset of DRF's alone the decorator's value answers
    and the hook is never read.

    An
    [`AdditionalInputRequired`][django_service_specs.services.additional_input_required.AdditionalInputRequired]
    answers ``422`` with its ``schema`` as raised on any viewset, DRF's own
    included. The restore runs inside the exception handler the view asks for,
    so the configured ``EXCEPTION_HANDLER`` runs once, and a ``handle_exception``
    override on the viewset still has the last word on the body.

    A detail action with no target selector is refused here. The spec's
    keywords are checked when its viewset is mounted: ``as_view()`` on a
    viewset built on this package's mixins asks the kernel's ``check_seeds``
    against the viewset's ``pool_seeds``, unless a service-kwargs hook of the
    viewset's may fill what it would refuse. On DRF's own ``GenericViewSet`` or
    ``ViewSet`` nothing asks it, and a seed nobody registers is the first
    request's ``TypeError``.

    A ``DiscriminatedAction`` in place of the spec is asked its own shape here
    and each of its variants as a spec is, and the request chooses which runs;
    a callable ``success_status`` or ``response_finalizer`` may then declare
    ``variant``.
    """
    drf_kwargs: dict[str, Any] = {"detail": detail}
    if methods is not None:
        drf_kwargs["methods"] = methods
    if url_path is not None:
        drf_kwargs["url_path"] = url_path
    if url_name is not None:
        drf_kwargs["url_name"] = url_name
    drf_kwargs.update(action_kwargs)

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        fn_label = getattr(fn, "__qualname__", repr(fn))
        # Viewset unknown here, so its ``get_<action>_service_kwargs`` is assumed permissive.
        checks: dict[str, Any] = {
            "label": f"@service_action {fn_label}",
            "detail": detail,
            "success_status": success_status,
            "response_finalizer": response_finalizer,
        }
        if isinstance(spec, DiscriminatedAction):
            _validate_discriminated(spec, **checks)
        else:
            _validate_kernel_spec(spec, **checks)

        @functools.wraps(fn)
        def handler(self: Any, request: Request, *args: Any, **kwargs: Any) -> HttpResponseBase:
            try:
                if isinstance(spec, DiscriminatedAction):
                    return dispatch_discriminated_action(
                        self,
                        request,
                        spec,
                        default_status=drf_status.HTTP_200_OK,
                        render_instance_on_none=detail,
                    )
                instance: Any = resolve_mutation_instance(self, spec) if detail else None
                # ``success_status`` resolves per request, so only the default (200) passes here.
                return dispatch_mutation_for_spec(
                    self,
                    request,
                    spec,
                    instance=instance,
                    default_status=drf_status.HTTP_200_OK,
                    render_instance_on_none=detail,
                )
            except _AdditionalInputAPIException:
                restore_schema_when_handled(self)
                raise

        handler._service_spec = spec  # ty: ignore[missing-attribute]
        handler._success_status = success_status  # ty: ignore[missing-attribute]
        handler._response_finalizer = response_finalizer  # ty: ignore[missing-attribute]
        return action(**drf_kwargs)(handler)

    return decorator
