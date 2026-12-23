from __future__ import annotations

from django.core.exceptions import ImproperlyConfigured
from django_service_specs.specs.selector_spec import SelectorSpec as KernelSelectorSpec

from django_spec_rest.views.utils import MountedView


def _uses_django_filter_backend(view_cls: type | MountedView) -> bool:
    """True when ``view_cls.filter_backends`` includes a ``DjangoFilterBackend``."""
    backends = getattr(view_cls, "filter_backends", None) or ()
    return any(
        any(
            getattr(klass, "__name__", "") == "DjangoFilterBackend"
            for klass in getattr(backend, "__mro__", ())
        )
        for backend in backends
    )


def validate_filter_set_no_backend_conflict(
    view_cls: type | MountedView,
    spec: KernelSelectorSpec,
    *,
    label: str,
) -> None:
    """Reject a list selector that sets ``filter_set`` *and* wires ``DjangoFilterBackend``."""
    if spec.filter_set is None or not _uses_django_filter_backend(view_cls):
        return
    raise ImproperlyConfigured(
        f"{label}: spec.filter_set is set and the view's filter_backends "
        "includes DjangoFilterBackend. `filter_set` replaces "
        "DjangoFilterBackend (both apply a FilterSet to the list queryset), so "
        "the queryset would be filtered twice. Drop DjangoFilterBackend from "
        "filter_backends for this action, or remove filter_set from the spec."
    )
