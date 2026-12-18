from __future__ import annotations

import json
from typing import Any

import pytest
from django.contrib.auth.models import User
from django_service_specs import dispatch
from rest_framework.test import APIRequestFactory, force_authenticate

from tests.recipes.caller_picks_the_scope import CLUB_POSTS, CLUB_POSTS_BY_CALLER, ClubPostsView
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
