from __future__ import annotations

from typing import Any, TypedDict

import pytest
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import Parameter, Parameters, SelectorKind, SelectorSpec, Unrestricted
from rest_framework import serializers
from rest_framework.test import APIRequestFactory

from django_spec_rest import SelectorListView
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from tests.testapp.models import Author, Post

pytestmark = pytest.mark.django_db


class _PostOut(serializers.Serializer):
    title = serializers.CharField()


def _posts_of(*, author_pk: int) -> Any:
    return Post.objects.filter(author_id=author_pk).order_by("id")


class _AuthorScope(TypedDict):
    author_pk: int


def test_a_route_capturing_what_the_spec_s_provider_fills_is_refused() -> None:
    a1, a2 = Author.objects.create(name="a1"), Author.objects.create(name="a2")
    Post.objects.create(title="a1-post", author=a1)
    Post.objects.create(title="a2-post", author=a2)

    def scope() -> _AuthorScope:
        return {"author_pk": a2.pk}

    spec = SelectorSpec(
        kind=SelectorKind.LIST,
        selector=_posts_of,
        reads=Parameters.of(Parameter("author_pk", "integer", required=True)),
        kwargs=scope,
        permissions=(Unrestricted(),),
        presenter=SerializerPresenter(_PostOut),
    )
    view = type("_View", (SelectorListView,), {"spec": spec})
    with pytest.raises(ImproperlyConfigured, match=r"The route captures \['author_pk'\]"):
        view.as_view()(APIRequestFactory().get("/"), author_pk=str(a1.pk))
