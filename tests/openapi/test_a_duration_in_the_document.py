from __future__ import annotations

from typing import Any

import pytest
from django.urls import path
from django_service_specs import ServiceSpec, Unrestricted
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.settings import patched_settings
from rest_framework import serializers
from rest_framework.settings import api_settings

from django_spec_rest import ServiceCreateView
from django_spec_rest.openapi import enable_openapi
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.service_specs.serializer_validator import SerializerValidator

pytestmark = pytest.mark.django_db

_DURATION = {"type": "string", "format": "duration"}
_PLAIN = {"type": "string"}


def _document(split: bool, **fields: serializers.DurationField) -> dict[str, dict[str, Any]]:
    lasts = type("LastsSerializer", (serializers.Serializer,), fields)
    view = type(
        "_Create",
        (ServiceCreateView,),
        {
            "spec": ServiceSpec(
                service=lambda *, data: data,
                permissions=(Unrestricted(),),
                validator=SerializerValidator(lasts),
                presenter=SerializerPresenter(lasts),
            )
        },
    ).as_view()
    enable_openapi()
    with patched_settings({"COMPONENT_SPLIT_REQUEST": split}):
        schema = SchemaGenerator(patterns=[path("lasts/", view)]).get_schema(None, public=True)
    return {name: c.get("properties", {}) for name, c in schema["components"]["schemas"].items()}


class TestADurationField:
    def test_is_a_duration_in_a_request_component_of_its_own(self) -> None:
        components = _document(True, plain=serializers.DurationField())
        assert components["LastsRequest"]["plain"] == _DURATION
        assert components["Lasts"]["plain"] == _PLAIN

    def test_is_no_duration_in_a_component_the_response_shares(self) -> None:
        assert _document(False, plain=serializers.DurationField())["Lasts"]["plain"] == _PLAIN

    @pytest.mark.skipif(
        "DURATION_FORMAT" not in api_settings.defaults, reason="DRF reads no duration format"
    )
    def test_writing_iso_8601_is_a_duration_both_ways(self) -> None:
        iso = serializers.DurationField(format="iso-8601")
        assert _document(False, iso=iso)["Lasts"]["iso"] == _DURATION
        split = _document(True, iso=serializers.DurationField(format="iso-8601"))
        assert (split["Lasts"]["iso"], split["LastsRequest"]["iso"]) == (_DURATION, _DURATION)
