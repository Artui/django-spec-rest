from __future__ import annotations

from typing import Any, TypedDict

import pytest
from django.contrib.auth.models import User
from django.db.models import QuerySet
from django_service_specs import (
    NotPermitted,
    Parameter,
    Parameters,
    PoolSeeds,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    apply_server_arguments,
    dispatch,
)
from rest_framework.permissions import BasePermission

from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from tests.recipes.values_the_server_bound import (
    CLUB_POST,
    VIEW_WITHOUT_THE_CLUB,
    view_of_the_bound_club,
    view_of_what_was_sent,
)
from tests.testapp.models import Author, Post

pytestmark = pytest.mark.django_db


@pytest.fixture
def ana() -> User:
    return User.objects.create(username="ana")


@pytest.fixture
def hers() -> Post:
    return Post.objects.create(title="Hers", author=Author.objects.create(name="ana"))


@pytest.fixture
def theirs() -> Post:
    return Post.objects.create(title="Theirs", author=Author.objects.create(name="bo"))


def _call(user: User, view: Any, **arguments: Any) -> Any:
    seeds = PoolSeeds().extend(view=view)
    return dispatch(CLUB_POST, principal=user, arguments=arguments, pool_seeds=seeds).value


def _bound_to(post: Post, sent: dict[str, Any]) -> dict[str, Any]:
    """What a mount hands ``dispatch`` once it has put its own club over the one sent."""
    server = ServerArguments(values={"club_pk": post.author_id})
    return apply_server_arguments(CLUB_POST, sent, server)


def test_the_check_asks_about_the_club_in_the_view_whatever_the_argument_says(
    ana: User, hers: Post, theirs: Post
) -> None:
    """``pk`` is left out of the view, so the check merges the arguments into its ``kwargs``."""
    with pytest.raises(NotPermitted):
        _call(ana, view_of_the_bound_club(theirs.author_id), club_pk=hers.author_id, pk=hers.pk)
    admitted = view_of_the_bound_club(hers.author_id)
    assert _call(ana, admitted, club_pk=theirs.author_id, pk=theirs.pk) == theirs


def test_a_view_holding_what_was_sent_admits_a_caller_to_a_club_they_are_not_in(
    ana: User, hers: Post, theirs: Post
) -> None:
    sent = {"club_pk": hers.author_id, "pk": theirs.pk}
    assert _call(ana, view_of_what_was_sent(sent), **_bound_to(theirs, sent)) == theirs


@pytest.mark.parametrize("left_out", [False, True], ids=["bound", "left out"])
def test_both_right_forms_ask_about_the_club_the_call_uses(
    left_out: bool, ana: User, hers: Post, theirs: Post
) -> None:
    def view(post: Post) -> Any:
        return VIEW_WITHOUT_THE_CLUB if left_out else view_of_the_bound_club(post.author_id)

    sent = {"club_pk": hers.author_id, "pk": theirs.pk}
    with pytest.raises(NotPermitted):
        _call(ana, view(theirs), **_bound_to(theirs, sent))
    sent = {"club_pk": theirs.author_id, "pk": hers.pk}
    assert _call(ana, view(hers), **_bound_to(hers, sent)) == hers


class _Club(TypedDict):
    club_pk: int


def test_a_value_a_provider_supplies_reaches_the_check_only_through_the_view(
    ana: User, theirs: Post
) -> None:
    asked: list[dict[str, Any]] = []

    class Asked(BasePermission):
        def has_permission(self, request: Any, view: Any) -> bool:
            asked.append(dict(view.kwargs))
            return True

    def provided() -> _Club:
        return {"club_pk": theirs.author_id}

    def post_of(*, club_pk: int, pk: int) -> QuerySet[Post]:
        return Post.objects.filter(author=club_pk, pk=pk)

    spec = SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=post_of,
        kwargs=provided,
        reads=Parameters.of(Parameter("pk", "integer", required=True)),
        permissions=(DRFPermissionCheck([Asked], route_reads=["club_pk", "pk"]),),
    )
    for view in (VIEW_WITHOUT_THE_CLUB, view_of_the_bound_club(theirs.author_id)):
        seeds = PoolSeeds().extend(view=view)
        result = dispatch(spec, principal=ana, arguments={"pk": theirs.pk}, pool_seeds=seeds)
        assert result.value == theirs
    assert asked == [{"pk": theirs.pk}, {"club_pk": theirs.author_id, "pk": theirs.pk}]
