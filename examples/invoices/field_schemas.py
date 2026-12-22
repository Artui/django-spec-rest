from __future__ import annotations

from django_service_specs import JsonSchemaRegistry

from invoices.serializers import InvoiceCodeField

FIELD_SCHEMAS = JsonSchemaRegistry().extend(fields=[(InvoiceCodeField, {"type": "string"})])
