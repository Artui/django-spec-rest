from __future__ import annotations

from typing import Any

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django_service_specs.authorization.not_permitted import NotPermitted
from django_service_specs.authorization.principal_unavailable import PrincipalUnavailable
from django_service_specs.dispatch.authorize_without_arguments import authorize_without_arguments
from django_service_specs.pool.pool_seeds import PoolSeeds
from rest_framework.exceptions import APIException

from django_spec_rest.service_specs.recording_spec import KernelSpec

_DENIALS = (NotPermitted, PrincipalUnavailable)
"""The kernel's two refusals of the caller, not the call: the edge answers them first."""

_RAISED_REFUSALS = (PermissionDenied, APIException)
"""What a check may raise to refuse rather than answer ``False``: Django's
``PermissionDenied`` and DRF's exceptions, which the view's exception handler
answers. Raised on no arguments they refuse as a ``False`` does, never read
as a check that cannot answer without them
(test_a_check_raising_a_refusal_refuses_whatever_the_body)."""


def judge_without_arguments(
    spec: KernelSpec,
    *,
    principal: Any,
    call_context: dict[str, Any] | None,
    pool_seeds: PoolSeeds,
) -> None:
    """Raise the denial ``spec``'s checks give ``principal`` with no arguments, if any."""
    try:
        authorize_without_arguments(
            spec, principal, call_context=call_context, pool_seeds=pool_seeds
        )
    except (*_DENIALS, *_RAISED_REFUSALS, ImproperlyConfigured):
        raise
    except Exception:  # noqa: BLE001 - a check that cannot answer without its arguments
        return
