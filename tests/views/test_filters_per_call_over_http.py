from __future__ import annotations

from typing import Any

import django_filters
import pytest
from django_service_specs import (
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
    call_transport,
)
from rest_framework import serializers
from rest_framework.test import APIRequestFactory

from django_spec_rest import REST_TRANSPORT, SelectorListView, ServiceUpdateView
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from tests.testapp.models import Author, Post
from tests.testapp.serializers import PostSerializer

pytestmark = pytest.mark.django_db

_OPEN = (Unrestricted(),)


class _RestDropsKind(django_filters.FilterSet):
    title = django_filters.CharFilter()
    kind = django_filters.CharFilter(field_name="body")

    class Meta:
        model = Post
        fields: list[str] = []

    @classmethod
    def filters_for_call(cls, *, call_context: dict[str, Any]) -> tuple[str, ...]:
        if call_transport(call_context) == REST_TRANSPORT:
            return ("title",)
        return tuple(cls.base_filters)


class _Views(serializers.Serializer):
    views = serializers.IntegerField()


def _count(*, instance: Post, data: dict[str, Any]) -> Post:
    instance.views = data["views"]
    instance.save()
    return instance


_LIST = type(
    "_List",
    (SelectorListView,),
    {
        "spec": SelectorSpec(
            kind=SelectorKind.LIST,
            selector=lambda: Post.objects.all(),
            permissions=_OPEN,
            presenter=SerializerPresenter(PostSerializer),
            filter_set=_RestDropsKind,
        )
    },
).as_view()

_UPDATE = type(
    "_Update",
    (ServiceUpdateView,),
    {
        "spec": ServiceSpec(
            service=_count,
            permissions=_OPEN,
            validator=SerializerValidator(_Views),
            presenter=SerializerPresenter(PostSerializer),
            instance_selector_spec=SelectorSpec(
                kind=SelectorKind.RETRIEVE,
                selector=lambda *, pk: Post.objects.filter(pk=pk),
                reads=Parameters.of(Parameter("pk", "integer", required=True)),
                filter_set=_RestDropsKind,
            ),
        )
    },
).as_view()


@pytest.fixture
def post() -> Post:
    return Post.objects.create(title="t", body="b", author=Author.objects.create(name="a"))


class TestAFilterDroppedUnderTheRestStamp:
    def test_a_list_drops_it_as_any_undeclared_key(self, post: Post) -> None:
        response = _LIST(APIRequestFactory().get("/?kind=zz"))
        assert response.status_code == 200
        assert [row["id"] for row in response.data] == [post.pk]

    def test_a_target_lookup_drops_it_as_a_list_does(self, post: Post) -> None:
        request = APIRequestFactory().patch("/?kind=zz", {"views": 3}, format="json")
        response = _UPDATE(request, pk=post.pk)
        assert response.status_code == 200, response.data
        assert response.data["views"] == 3

    def test_a_filter_declared_to_rest_still_narrows_the_target(self, post: Post) -> None:
        request = APIRequestFactory().patch("/?title=zz", {"views": 3}, format="json")
        assert _UPDATE(request, pk=post.pk).status_code == 404
