from __future__ import annotations

from django.apps import AppConfig


class InvoicesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "invoices"

    def ready(self) -> None:
        # Once the app registry is loaded, and before the URLconf imports the views.
        from django_spec_rest.openapi import enable_openapi  # noqa: PLC0415 - needs the registry

        enable_openapi()
