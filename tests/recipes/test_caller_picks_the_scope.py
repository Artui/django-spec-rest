from __future__ import annotations

import json
from typing import Any

import pytest
from django.contrib.auth.models import User
from django_service_specs import ContextRowNotFound, check_call, dispatch
from rest_framework.test import APIRequestFactory, force_authenticate

from tests.recipes.caller_picks_the_scope import (
    CLUB_POSTS,
    CLUB_POSTS_BY_CALLER,
    ClubPostsByCallerView,
    ClubPostsView,
    NewClubPostByCallerView,
)
from tests.testapp.models import Author, Post

pytestmark = pytest.mark.django_db


def _club(name: str, *titles: str) -> Author:
    club = Author.objects.create(name=name)
    for title in titles:
        Post.objects.create(title=title, author=club)
    return club


def _titles(rows: Any) -> list[str]:
    return [row["title"] if isinstance(row, dict) else row.title for row in rows]


def test_the_http_route_keeps_the_original_spec_and_reads_the_url() -> None:
    club = _club("ana", "One", "Two")
    request = APIRequestFactory().get("/")
    force_authenticate(request, user=User.objects.create(username="ana"))
    response = ClubPostsView.as_view()(request, club_pk=str(club.pk))
    response.render()
    assert _titles(json.loads(response.content)) == ["One", "Two"]
    assert CLUB_POSTS.context_arguments is None


def test_a_stand_in_view_built_from_the_caller_s_arguments_serves_the_same_spec() -> None:
    club = _club("ana", "One", "Two")
    ana = User.objects.create(username="ana")
    result = dispatch(CLUB_POSTS_BY_CALLER, principal=ana, arguments={"club": club.pk})
    assert _titles(result.value) == ["One", "Two"]


def test_the_caller_s_arguments_are_what_scope_the_call() -> None:
    mine = _club("ana", "Mine")
    theirs = _club("bo", "Theirs")
    ana = User.objects.create(username="ana")
    assert _titles(
        dispatch(CLUB_POSTS_BY_CALLER, principal=ana, arguments={"club": mine.pk}).value
    ) == ["Mine"]
    refused = dispatch(CLUB_POSTS_BY_CALLER, principal=ana, arguments={"club": theirs.pk})
    assert refused.kind == "not_found"


def test_a_club_the_caller_is_not_in_is_answered_as_one_that_does_not_exist() -> None:
    theirs = _club("bo", "Theirs")
    ana = User.objects.create(username="ana")
    other = dispatch(CLUB_POSTS_BY_CALLER, principal=ana, arguments={"club": theirs.pk})
    missing = dispatch(CLUB_POSTS_BY_CALLER, principal=ana, arguments={"club": theirs.pk + 99})
    assert (other.kind, other.value) == (missing.kind, missing.value) == ("not_found", None)
    with pytest.raises(ContextRowNotFound):
        check_call(CLUB_POSTS_BY_CALLER, principal=ana, arguments={"club": theirs.pk})


def test_the_copy_lists_the_club_as_a_required_argument() -> None:
    items = CLUB_POSTS_BY_CALLER.parameters().items
    assert [(item.name, item.required) for item in items] == [("club", True)]


def _served(view: Any, request: Any, user: User) -> tuple[int, Any]:
    force_authenticate(request, user=user)
    response = view.as_view()(request)
    response.render()
    return response.status_code, json.loads(response.content)


def test_a_route_serving_the_copy_reads_the_club_from_the_query_string() -> None:
    mine = _club("ana", "Mine")
    _club("bo", "Theirs")
    ana = User.objects.create(username="ana")
    get = APIRequestFactory().get
    status, rows = _served(ClubPostsByCallerView, get("/", {"club": mine.pk}), ana)
    assert (status, _titles(rows)) == (200, ["Mine"])


def test_a_route_serving_the_copy_takes_the_club_from_the_body() -> None:
    mine = _club("ana")
    ana = User.objects.create(username="ana")
    request = APIRequestFactory().post("/", {"club": mine.pk, "title": "New"}, format="json")
    assert _served(NewClubPostByCallerView, request, ana) == (201, {"title": "New"})
    assert list(mine.posts.values_list("title", flat=True)) == ["New"]


def test_a_route_answers_a_club_the_caller_is_not_in_as_one_that_does_not_exist() -> None:
    theirs = _club("bo", "Theirs")
    ana = User.objects.create(username="ana")
    factory = APIRequestFactory()
    answers = [
        _served(ClubPostsByCallerView, factory.get("/", {"club": club}), ana)
        for club in (theirs.pk, theirs.pk + 99)
    ] + [
        _served(
            NewClubPostByCallerView,
            factory.post("/", {"club": club, "title": "New"}, format="json"),
            ana,
        )
        for club in (theirs.pk, theirs.pk + 99)
    ]
    assert answers == [(404, {"detail": "Not found."})] * 4
    assert list(Post.objects.values_list("title", flat=True)) == ["Theirs"]


def test_a_route_refuses_a_call_naming_no_club() -> None:
    ana = User.objects.create(username="ana")
    status, body = _served(ClubPostsByCallerView, APIRequestFactory().get("/"), ana)
    assert (status, body) == (400, {"club": ["This field is required."]})


def test_a_route_capture_of_the_club_fills_it_and_ignores_one_sent_beside_it() -> None:
    mine = _club("ana", "Mine")
    theirs = _club("bo", "Theirs")
    ana = User.objects.create(username="ana")
    get = APIRequestFactory().get

    def served(capture: int, sent: int) -> tuple[int, Any]:
        request = get("/", {"club": sent})
        force_authenticate(request, user=ana)
        response = ClubPostsByCallerView.as_view()(request, club=str(capture))
        response.render()
        return response.status_code, json.loads(response.content)

    assert served(mine.pk, theirs.pk) == (200, [{"title": "Mine"}])
    assert served(theirs.pk, mine.pk) == (404, {"detail": "Not found."})
