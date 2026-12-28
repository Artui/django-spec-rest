from __future__ import annotations

from typing import Any

from django_spec_rest.openapi import resolve_selector_spec, resolve_service_spec
from django_spec_rest.openapi.service_auto_schema import ServiceAutoSchema


class InvoicesSchema(ServiceAutoSchema):
    """The project's schema class, which ``enable_openapi(schema_class=...)`` is given."""

    def documents_caller_refusals(self, spec: Any) -> bool:
        """Leave the 401 and 403 off the customer's own invoices, whose client signs in first."""
        return not self.path.startswith("/my-invoices/") and super().documents_caller_refusals(spec)

    def get_tags(self) -> list[str]:
        """Tag an operation by the kind of spec that serves it."""
        tags = super().get_tags()
        if resolve_selector_spec(self.view) is not None:
            return [*tags, "reads"]
        if resolve_service_spec(self.view) is not None:
            return [*tags, "writes"]
        return tags
