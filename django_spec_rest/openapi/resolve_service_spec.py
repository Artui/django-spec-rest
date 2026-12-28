from __future__ import annotations

from typing import Any

from django_service_specs.specs.service_spec import ServiceSpec as KernelServiceSpec

from django_spec_rest.openapi._served import served


def resolve_service_spec(view: Any) -> KernelServiceSpec | None:
    """The ``ServiceSpec`` serving ``view``'s current write, or ``None`` where none does.

    For a subclass of
    [`ServiceAutoSchema`][django_spec_rest.openapi.service_auto_schema.ServiceAutoSchema],
    which asks it of its own ``self.view``: a standalone view's ``spec``, the
    ``@service_action`` the current action is decorated with, or its
    ``action_specs`` entry.
    A ``DiscriminatedAction`` is no one spec, so it answers ``None``.
    """
    return served(view, KernelServiceSpec, "_service_spec")
