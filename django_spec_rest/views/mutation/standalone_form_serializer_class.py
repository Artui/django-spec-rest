from __future__ import annotations

from typing import Any

from django_service_specs.specs.service_spec import ServiceSpec as KernelServiceSpec
from rest_framework.serializers import BaseSerializer

from django_spec_rest.views.mutation.kernel_input_serializer_class import (
    kernel_input_serializer_class,
)


def standalone_form_serializer_class(view: Any) -> type[BaseSerializer[Any]] | None:
    """The answer a standalone create or update view gives, or ``None`` to resolve as DRF does."""
    spec = getattr(view, "spec", None)
    if isinstance(spec, KernelServiceSpec) and getattr(view, "serializer_class", None) is None:
        return kernel_input_serializer_class(spec)
    return None
