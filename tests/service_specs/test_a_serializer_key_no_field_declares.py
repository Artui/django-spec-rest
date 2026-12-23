from __future__ import annotations

from typing import Any

import pytest
from django_service_specs import (
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    UnknownArguments,
    Unrestricted,
)
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory

from django_spec_rest import SelectorListView
from django_spec_rest.dispatch import dispatch_kernel_spec as edge_module
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from tests.views.test_kernel_views import _CreateView

pytestmark = pytest.mark.django_db

_factory = APIRequestFactory()
_OPEN = (Unrestricted(),)
_UNKNOWN = ["Unknown argument."]


@pytest.fixture(params=[UnknownArguments.REJECT, UnknownArguments.IGNORE], ids=["reject", "ignore"])
def policy(request: Any, monkeypatch: pytest.MonkeyPatch) -> UnknownArguments:
    """The HTTP edge's policy, set to each answer in turn."""
    monkeypatch.setattr(edge_module, "UNKNOWN_ARGUMENTS", request.param)
    return request.param


class _TitleIn(serializers.Serializer):
    title = serializers.CharField()


def _post(spec: ServiceSpec, body: Any) -> Response:
    view = type("_View", (_CreateView,), {"spec": spec}).as_view()
    return view(_factory.post("/", body, format="json"))


def _messages(detail: Any) -> list[str]:
    return [str(message) for message in detail]


def test_a_selector_callers_serializer_key_is_unknown(policy: UnknownArguments) -> None:
    seen: list[Any] = []

    def titles(*, title: str) -> list[Any]:
        seen.append(title)
        return []

    spec = SelectorSpec(
        kind=SelectorKind.LIST,
        selector=titles,
        reads=Parameters.of(Parameter("title", "string", required=True)),
        permissions=_OPEN,
    )
    view = type("_View", (SelectorListView,), {"spec": spec, "serializer_class": _TitleIn})

    response = view.as_view()(_factory.get("/?title=t&serializer=spoofed"))

    if policy is UnknownArguments.REJECT:
        assert response.status_code == 400
        # The whole body: the key is the wire name the caller sent, and nothing else is refused.
        assert response.data == {"serializer": _UNKNOWN}
        assert seen == []
    else:
        assert response.status_code == 200, response.data
        assert seen == ["t"]


@pytest.mark.parametrize("validated", [True, False], ids=["validated", "no-validator"])
def test_a_service_callers_serializer_key_is_unknown(
    policy: UnknownArguments, validated: bool
) -> None:
    seen: list[Any] = []
    if validated:
        spec = ServiceSpec(
            service=lambda *, data: seen.append(dict(data)),
            permissions=_OPEN,
            validator=SerializerValidator(_TitleIn),
            atomic=False,
        )
        body: dict[str, Any] = {"title": "t"}
    else:
        spec = ServiceSpec(service=lambda: seen.append({}), permissions=_OPEN, atomic=False)
        body = {}

    response = _post(spec, {**body, "serializer": "spoofed"})

    if policy is UnknownArguments.REJECT:
        assert response.status_code == 400
        assert _messages(response.data["serializer"]) == _UNKNOWN
        assert seen == []
    else:
        assert response.status_code == 204, response.data
        assert seen == [body]


def test_a_rows_serializer_key_is_unknown(policy: UnknownArguments) -> None:
    """A ``many`` spec's rows are the kernel's as sent, so the key is a row's unknown argument."""
    seen: list[Any] = []
    spec = ServiceSpec(
        service=lambda *, data: seen.extend(dict(row) for row in data),
        permissions=_OPEN,
        validator=SerializerValidator(_TitleIn),
        many=True,
        atomic=False,
    )

    response = _post(spec, [{"title": "a", "serializer": "spoofed"}])

    if policy is UnknownArguments.REJECT:
        assert response.status_code == 400
        assert _messages(response.data["items"][0]["serializer"]) == _UNKNOWN
        assert seen == []
    else:
        assert response.status_code == 204, response.data
        assert seen == [{"title": "a"}]
