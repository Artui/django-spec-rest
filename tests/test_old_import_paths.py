from __future__ import annotations

import importlib

import pytest


@pytest.mark.parametrize(
    "name",
    [
        "is_overridden",
        "refuse_a_stray_variant",
        "validate_discriminated_action",
        "validate_filter_set_no_backend_conflict",
        "validate_link_routes",
        "validate_mutation_view_spec",
        "validate_selector_view_spec",
    ],
)
def test_a_check_is_importable_from_spec_validation(name: str) -> None:
    package = importlib.import_module("django_spec_rest.views.spec_validation")
    module = importlib.import_module(f"{package.__name__}.{name}")
    assert getattr(package, name) is getattr(module, name)
    assert name in package.__all__
