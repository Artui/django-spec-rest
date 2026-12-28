from __future__ import annotations

from typing import Any

from django_service_specs.specs.selector_spec import SelectorSpec as KernelSelectorSpec

from django_spec_rest.openapi._served import served


def resolve_selector_spec(view: Any) -> KernelSelectorSpec | None:
    """The ``SelectorSpec`` serving ``view``'s current read, or ``None`` where none does.

    For a subclass of
    [`ServiceAutoSchema`][django_spec_rest.openapi.service_auto_schema.ServiceAutoSchema],
    which asks it of its own ``self.view``: a standalone view's ``spec``, the
    ``@selector_action`` the current action is decorated with, or its
    ``action_specs`` entry.
    """
    return served(view, KernelSelectorSpec, "_selector_spec")
