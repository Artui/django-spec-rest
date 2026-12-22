from __future__ import annotations

from django.apps import AppConfig


class InvoicesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "invoices"

    def ready(self) -> None:
        # REST_FRAMEWORK's classes load with this import and may import models: not at the top.
        from django_spec_rest.openapi import enable_openapi  # noqa: PLC0415 - loads DRF's views

        enable_openapi()
