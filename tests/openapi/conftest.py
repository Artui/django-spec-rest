from __future__ import annotations

from collections.abc import Iterator

import pytest
from django.test import override_settings

from django_spec_rest import (
    SelectorListMixin,
    SelectorListView,
    SelectorRetrieveMixin,
    SelectorRetrieveView,
    SelectorViewSet,
    ServiceCreateMixin,
    ServiceCreateView,
    ServiceDeleteView,
    ServiceDestroyMixin,
    ServiceUpdateMixin,
    ServiceUpdateView,
    ServiceViewSet,
)
from tests import documented_settings

# The classes ``enable_openapi()`` sets its schema on.
ENABLED = (
    ServiceCreateView,
    ServiceUpdateView,
    ServiceDeleteView,
    SelectorListView,
    SelectorRetrieveView,
    ServiceViewSet,
    SelectorViewSet,
    ServiceCreateMixin,
    ServiceUpdateMixin,
    ServiceDestroyMixin,
    SelectorListMixin,
    SelectorRetrieveMixin,
)


@pytest.fixture
def documented_setup() -> Iterator[None]:
    """The setup ``docs/openapi.md`` gives a project, before ``enable_openapi()`` runs."""
    saved = {cls: vars(cls)["schema"] for cls in ENABLED if "schema" in vars(cls)}
    for cls in saved:
        del cls.schema
    try:
        with override_settings(REST_FRAMEWORK=documented_settings.REST_FRAMEWORK):
            yield
    finally:
        for cls in ENABLED:
            if cls in saved:
                cls.schema = saved[cls]
            elif "schema" in vars(cls):
                del cls.schema
