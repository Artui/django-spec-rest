from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, TypedDict

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import User
from django.core.checks import run_checks
from django.shortcuts import get_object_or_404
from django_service_specs import (
    ContextArguments,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)
from rest_framework import serializers
from rest_framework.test import APIRequestFactory, force_authenticate

from django_spec_rest import (
    SelectorListView,
    SelectorRetrieveView,
    ServiceCreateView,
    ServiceUpdateView,
    ServiceViewSet,
)
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from tests.testapp.models import Author, Post

pytestmark = pytest.mark.django_db

BUILT: list[dict[str, Any]] = []
SEEN: list[Any] = []


def club_view(*, user: Any, arguments: Any) -> dict[str, Any]:
    BUILT.append(dict(arguments))
    club = get_object_or_404(Author.objects.filter(name=user.username), pk=arguments["club"])
    return {"view": SimpleNamespace(kwargs={"club_pk": club.pk})}


class Scope(TypedDict):
    club_pk: int


def scope(*, view: Any) -> Scope:
    return {"club_pk": view.kwargs["club_pk"]}


class Titled(serializers.Serializer):
    title = serializers.CharField(max_length=20)

    def validate_title(self, value: str) -> str:
        SEEN.append(self.context["view"])
        return value


class Shown(serializers.Serializer):
    title = serializers.CharField()
    club = serializers.SerializerMethodField()

    def get_club(self, row: Any) -> Any:
        return self.context["view"].kwargs.get("club_pk")


class Tenanted(serializers.Serializer):
    title = serializers.CharField()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        SEEN.append(self.context["tenant"])
        return attrs


def club_rows(*, club_pk: int) -> Any:
    return Post.objects.filter(author_id=club_pk).order_by("pk")


def club_row(*, club_pk: int) -> Post | None:
    return club_rows(club_pk=club_pk).first()


def create(*, data: dict[str, Any], club_pk: int) -> Post:
    return Post.objects.create(title=data["title"], author_id=club_pk)


async def acreate(*, data: dict[str, Any], club_pk: int) -> Post:
    return await sync_to_async(create)(data=data, club_pk=club_pk)


def rename(*, instance: Post, data: dict[str, Any]) -> Post:
    instance.title = data.get("title", instance.title)
    instance.save()
    return instance


def club_post(*, pk: int, club_pk: int) -> Post | None:
    return Post.objects.filter(pk=pk, author_id=club_pk).first()


CLUB = ContextArguments(
    parameters=Parameters.of(Parameter("club", "integer", required=True)),
    build=club_view,
)
_OPEN = (Unrestricted(),)


def _write(service: Any) -> ServiceSpec:
    return ServiceSpec(
        service=service,
        kwargs=scope,
        validator=SerializerValidator(Titled),
        permissions=_OPEN,
        presenter=SerializerPresenter(Shown),
        context_arguments=CLUB,
    )


CREATE = _write(create)
ACREATE = _write(acreate)
RENAME = ServiceSpec(
    service=rename,
    validator=SerializerValidator(Titled),
    instance_selector_spec=SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=club_post,
        kwargs=scope,
        reads=Parameters.of(Parameter("pk", "integer", required=True)),
    ),
    permissions=_OPEN,
    presenter=SerializerPresenter(Titled),
    context_arguments=CLUB,
)


ROWS = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=club_rows,
    kwargs=scope,
    permissions=_OPEN,
    presenter=SerializerPresenter(Shown),
    context_arguments=CLUB,
)
ROW = SelectorSpec(
    kind=SelectorKind.RETRIEVE,
    selector=club_row,
    kwargs=scope,
    permissions=_OPEN,
    presenter=SerializerPresenter(Shown),
    context_arguments=CLUB,
)
TENANTED = ServiceSpec(
    service=create,
    kwargs=scope,
    validator=SerializerValidator(Tenanted),
    permissions=_OPEN,
    presenter=SerializerPresenter(Tenanted),
    context_arguments=CLUB,
)


class ClubPostViewSet(ServiceViewSet):
    queryset = Post.objects.all()
    action_specs = {
        "list": ROWS,
        "retrieve": ROW,
        "create": CREATE,
        "update": RENAME,
        "partial_update": RENAME,
    }


class TenantView(ServiceCreateView):
    spec = TENANTED

    def get_serializer_context(self) -> dict[str, Any]:
        return {**super().get_serializer_context(), "tenant": None}


@pytest.fixture
def ana() -> User:
    BUILT.clear()
    SEEN.clear()
    return User.objects.create(username="ana")


@pytest.fixture
def mine() -> Author:
    return Author.objects.create(name="ana")


@pytest.fixture
def theirs() -> Author:
    return Author.objects.create(name="bo")


def _send(view: Any, method: str, body: Any, user: User, fmt: str = "json", **kwargs: Any) -> Any:
    request = getattr(APIRequestFactory(), method)("/", body, format=fmt)
    force_authenticate(request, user=user)
    response = view(request, **kwargs)
    response.render()
    return response.status_code, json.loads(response.content or b"null")


@pytest.mark.parametrize("fmt", ["json", "multipart"])
@pytest.mark.parametrize("spec", [CREATE, ACREATE], ids=["sync", "async"])
def test_a_write_takes_the_scope_from_the_body_and_builds_it_once(
    ana: User, mine: Author, fmt: str, spec: ServiceSpec
) -> None:
    view = ServiceCreateView.as_view(spec=spec)
    status, body = _send(view, "post", {"club": mine.pk, "title": "New"}, ana, fmt)
    assert (status, body) == (201, {"title": "New", "club": mine.pk})
    assert list(Post.objects.values_list("title", "author_id")) == [("New", mine.pk)]
    assert [{"club": mine.pk}] == BUILT
    assert [seen.kwargs for seen in SEEN] == [{"club_pk": mine.pk}]


@pytest.mark.parametrize("title", ["Fine", "x" * 30])
def test_a_write_to_a_club_the_caller_is_not_in_answers_as_one_that_does_not_exist(
    ana: User, theirs: Author, title: str
) -> None:
    view = ServiceCreateView.as_view(spec=CREATE)
    other = _send(view, "post", {"club": theirs.pk, "title": title}, ana)
    missing = _send(view, "post", {"club": theirs.pk + 99, "title": title}, ana)
    assert other == missing == (404, {"detail": "Not found."})
    assert not Post.objects.exists()


def test_a_write_naming_no_scope_is_refused_before_build(ana: User) -> None:
    view = ServiceCreateView.as_view(spec=CREATE)
    status, body = _send(view, "post", {"title": "New"}, ana)
    assert (status, body["club"]) == (400, ["This field is required."])
    assert BUILT == []


@pytest.mark.parametrize("method", ["put", "patch"])
def test_an_update_finds_its_target_in_the_scope_and_builds_it_once(
    ana: User, mine: Author, theirs: Author, method: str
) -> None:
    post = Post.objects.create(title="Old", author=mine)
    view = ServiceUpdateView.as_view(spec=RENAME)
    sent = {"club": mine.pk, "title": "Renamed"}
    assert _send(view, method, sent, ana, pk=post.pk) == (200, {"title": "Renamed"})
    assert [{"club": mine.pk}] == BUILT
    elsewhere = _send(view, method, {"club": mine.pk, "title": "No"}, ana, pk=post.pk + 99)
    assert elsewhere == (404, {"detail": "Not found."})
    other = _send(view, method, {"club": theirs.pk, "title": "No"}, ana, pk=post.pk)
    assert other == elsewhere


def test_a_viewset_serves_the_copy_on_its_actions(ana: User, mine: Author) -> None:
    assert run_checks() == []
    post = Post.objects.create(title="Old", author=mine)
    created = _send(
        ClubPostViewSet.as_view({"post": "create"}), "post", {"club": mine.pk, "title": "New"}, ana
    )
    patched = _send(
        ClubPostViewSet.as_view({"patch": "partial_update"}),
        "patch",
        {"club": mine.pk, "title": "Renamed"},
        ana,
        pk=post.pk,
    )
    listed = _send(ClubPostViewSet.as_view({"get": "list"}), "get", {"club": mine.pk}, ana)
    one = _send(
        ClubPostViewSet.as_view({"get": "retrieve"}), "get", {"club": mine.pk}, ana, pk=post.pk
    )
    assert created == (201, {"title": "New", "club": mine.pk})
    assert patched == (200, {"title": "Renamed"})
    renamed, new = {"title": "Renamed", "club": mine.pk}, {"title": "New", "club": mine.pk}
    assert (listed, one) == ((200, [renamed, new]), (200, renamed))
    assert [{"club": mine.pk}] * 4 == BUILT


@pytest.mark.parametrize("view", [SelectorListView, SelectorRetrieveView])
def test_a_read_takes_the_scope_from_the_query_string_and_builds_it_once(
    ana: User, mine: Author, theirs: Author, view: Any
) -> None:
    Post.objects.create(title="Mine", author=mine)
    Post.objects.create(title="Theirs", author=theirs)
    spec = ROWS if view is SelectorListView else ROW
    status, body = _send(view.as_view(spec=spec), "get", {"club": mine.pk}, ana)
    rows = body if isinstance(body, list) else [body]
    assert (status, rows) == (200, [{"title": "Mine", "club": mine.pk}])
    assert [{"club": mine.pk}] == BUILT
    elsewhere = _send(view.as_view(spec=spec), "get", {"club": theirs.pk}, ana)
    assert elsewhere == (404, {"detail": "Not found."})


def test_a_host_s_own_context_value_of_none_reaches_the_serializer(ana: User, mine: Author) -> None:
    status, _ = _send(TenantView.as_view(), "post", {"club": mine.pk, "title": "New"}, ana)
    assert (status, SEEN) == (201, [None])
