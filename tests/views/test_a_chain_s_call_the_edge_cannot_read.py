from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import User
from django_service_specs import ServiceSpec
from rest_framework.permissions import BasePermission
from rest_framework.serializers import CharField, Serializer

from django_spec_rest import ServiceCreateView
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from tests.impersonation import AsHeader, factory, people

pytestmark = pytest.mark.django_db

# The agent is request.user and passes; the customer, the other link, does not.
_CHAIN = {"X-User": "agent", "X-For": "customer"}
_NOT_AN_OBJECT = b"[1]"
_UNPARSEABLE = b"{"


@pytest.fixture(autouse=True)
def _people() -> tuple[User, User]:
    return people()


class _StaffOnly(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        return request.user.is_staff


class _Title(Serializer):
    title = CharField()


class _Create(AsHeader, ServiceCreateView):
    spec = ServiceSpec(
        service=lambda *, data: None,
        permissions=(DRFPermissionCheck([_StaffOnly]),),
        validator=SerializerValidator(_Title),
    )


class _ReadsTheBodyInAHook(_Create):
    def get_input_data(self, request: Any) -> Any:
        return request.data


def _status(view: type, body: bytes, headers: dict[str, str]) -> int:
    request = factory.generic("POST", "/", body, content_type="application/json", headers=headers)
    return view.as_view()(request).status_code


@pytest.mark.parametrize(
    ("view", "body"),
    [
        (_Create, _NOT_AN_OBJECT),
        (_Create, _UNPARSEABLE),
        (_ReadsTheBodyInAHook, _UNPARSEABLE),
    ],
    ids=["arguments", "the body", "a view hook's read"],
)
def test_a_chain_with_a_refused_link_is_refused_before_it_is_told_why(
    view: type, body: bytes
) -> None:
    assert _status(view, body, _CHAIN) == 403
    assert _status(view, body, {"X-User": "agent"}) == 400
