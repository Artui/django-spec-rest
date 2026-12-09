from __future__ import annotations

from typing import Any

import pytest
from django_service_specs import ServiceSpec, Unrestricted
from rest_framework import serializers
from rest_framework.test import APIRequestFactory

from django_spec_rest import ServiceCreateView
from django_spec_rest.service_specs.serializer_validator import SerializerValidator

pytestmark = pytest.mark.django_db

_DRF_S = "Duration has wrong format. Use one of these formats instead: [DD] [HH:[MM:]]ss[.uuuuuu]."


class _Lasts(serializers.Serializer):
    lasts = serializers.DurationField()


def _echo(*, data: dict[str, Any]) -> dict[str, Any]:
    return {"lasts": str(data["lasts"])}


_CREATE = type(
    "_Create",
    (ServiceCreateView,),
    {
        "spec": ServiceSpec(
            service=_echo, permissions=(Unrestricted(),), validator=SerializerValidator(_Lasts)
        )
    },
).as_view()


def _sent(value: Any) -> tuple[int, Any]:
    response = _CREATE(APIRequestFactory().post("/", {"lasts": value}, format="json"))
    return response.status_code, response.data


@pytest.mark.parametrize("value", ["01:30:00", "1 01:30:00", "PT1H30M", "P0DT01H30M00S"])
def test_each_spelling_drf_reads_is_taken(value: str) -> None:
    status, _ = _sent(value)
    assert status == 201


def test_a_value_no_parser_reads_is_refused_by_the_kernel_s_check() -> None:
    assert _sent("xx") == (400, {"lasts": ["Enter a valid duration."]})


def test_a_value_only_the_kernel_reads_is_refused_by_drf() -> None:
    assert _sent("P1Y") == (400, {"lasts": [_DRF_S]})
