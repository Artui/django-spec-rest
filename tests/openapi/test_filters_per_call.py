from __future__ import annotations

from typing import Any

import django_filters
import pytest
from django.urls import path
from django_service_specs import (
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
    call_transport,
)
from drf_spectacular.generators import SchemaGenerator
from rest_framework import serializers

from django_spec_rest import (
    REST_TRANSPORT,
    SelectorListView,
    SelectorRetrieveView,
    ServiceUpdateView,
)
from django_spec_rest.openapi import enable_openapi
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from tests.testapp.models import Post
from tests.testapp.serializers import PostSerializer

pytestmark = pytest.mark.django_db

_OPEN = (Unrestricted(),)


class _RestDropsKind(django_filters.FilterSet):
    title = django_filters.CharFilter(lookup_expr="icontains")
    kind = django_filters.ChoiceFilter(field_name="body", choices=[("a", "A"), ("b", "B")])

    class Meta:
        model = Post
        fields: list[str] = []

    @classmethod
    def filters_for_call(cls, *, call_context: dict[str, Any]) -> tuple[str, ...]:
        if call_transport(call_context) == REST_TRANSPORT:
            return ("title",)
        return tuple(cls.base_filters)


class _RestDropsAll(_RestDropsKind):
    @classmethod
    def filters_for_call(cls, *, call_context: dict[str, Any]) -> tuple[str, ...]:
        return () if call_transport(call_context) == REST_TRANSPORT else tuple(cls.base_filters)


def _spec(kind: SelectorKind, filter_set: type) -> SelectorSpec:
    return SelectorSpec(
        kind=kind,
        selector=lambda **_: Post.objects.all(),
        permissions=_OPEN,
        presenter=SerializerPresenter(PostSerializer),
        filter_set=filter_set,
    )


class _Views(serializers.Serializer):
    views = serializers.IntegerField()


_COUNT = ServiceSpec(
    service=lambda *, instance, data: instance,
    permissions=_OPEN,
    validator=SerializerValidator(_Views),
    presenter=SerializerPresenter(PostSerializer),
    instance_selector_spec=SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=lambda **_: Post.objects.all(),
        reads=Parameters.of(Parameter("pk", "integer", required=True)),
        filter_set=_RestDropsKind,
    ),
)


def _view(base: type, spec: SelectorSpec | ServiceSpec) -> Any:
    return type("_View", (base,), {"spec": spec}).as_view()


urlpatterns = [
    path("posts/", _view(SelectorListView, _spec(SelectorKind.LIST, _RestDropsKind))),
    path("bare/", _view(SelectorListView, _spec(SelectorKind.LIST, _RestDropsAll))),
    path(
        "by-kind/<kind>/", _view(SelectorRetrieveView, _spec(SelectorKind.RETRIEVE, _RestDropsKind))
    ),
    path("count/<pk>/<kind>/", _view(ServiceUpdateView, _COUNT)),
]


@pytest.fixture(scope="module", autouse=True)
def _enable_openapi() -> None:
    enable_openapi()


@pytest.fixture(scope="module")
def schema() -> dict[str, Any]:
    return SchemaGenerator(patterns=urlpatterns).get_schema(request=None, public=True)


def _parameters(schema: dict[str, Any], route: str, method: str = "get") -> dict[str, Any]:
    return {p["name"]: p for p in schema["paths"][route][method].get("parameters", ())}


class TestAFilterDroppedUnderTheRestStamp:
    def test_a_list_documents_only_the_filters_declared_to_rest(
        self, schema: dict[str, Any]
    ) -> None:
        assert set(_parameters(schema, "/posts/")) == {"title"}

    def test_a_list_with_every_filter_dropped_documents_no_400(
        self, schema: dict[str, Any]
    ) -> None:
        operation = schema["paths"]["/bare/"]["get"]
        assert "parameters" not in operation
        assert "400" not in operation["responses"]

    def test_a_path_capture_is_not_typed_by_a_dropped_filter(self, schema: dict[str, Any]) -> None:
        captured = _parameters(schema, "/by-kind/{kind}/")["kind"]
        assert captured["in"] == "path"
        assert "enum" not in captured["schema"]

    def test_a_service_s_path_capture_is_not_typed_by_its_target_s_dropped_filter(
        self, schema: dict[str, Any]
    ) -> None:
        captured = _parameters(schema, "/count/{id}/{kind}/", "patch")["kind"]
        assert captured["in"] == "path"
        assert "enum" not in captured["schema"]
