from __future__ import annotations

from django.core.exceptions import ImproperlyConfigured
from django_service_specs.registry.spec_registry import SpecRegistry

from django_spec_rest.views.utils import MountedView


def validate_link_routes(view_cls: type | MountedView) -> None:
    """Refuse a ``link_routes`` that is not a ``SpecRegistry``, without reversing anything."""
    routes = getattr(view_cls, "link_routes", None)
    if routes is not None and not isinstance(routes, SpecRegistry):
        raise ImproperlyConfigured(
            f"{view_cls.__name__}.link_routes must be a SpecRegistry named by URL pattern "
            f"names, or None; got {type(routes).__name__}."
        )
