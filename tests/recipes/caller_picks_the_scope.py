from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from django.db.models import QuerySet
from django.shortcuts import get_object_or_404
from django_service_specs import (
    ContextArguments,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
)
from rest_framework import serializers
from rest_framework.permissions import BasePermission

from django_spec_rest import SelectorListView
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from tests.testapp.models import Author, Post


# --8<-- [start:spec]
class IsClubMember(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        return Author.objects.filter(pk=view.kwargs["club_pk"], name=request.user.username).exists()


class PostRow(serializers.Serializer):
    title = serializers.CharField()


def scope(*, view: Any) -> dict[str, Any]:
    return {"club_pk": view.kwargs["club_pk"]}


def club_posts(*, club_pk: int) -> QuerySet[Post]:
    return Post.objects.filter(author=club_pk).order_by("pk")


CLUB_POSTS = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=club_posts,
    kwargs=scope,
    permissions=(DRFPermissionCheck([IsClubMember]),),
    presenter=SerializerPresenter(PostRow),
)


class ClubPostsView(SelectorListView):
    spec = CLUB_POSTS


# --8<-- [end:spec]


# --8<-- [start:copy]
def club_view(*, user: Any, arguments: Any) -> dict[str, Any]:
    club = get_object_or_404(Author.objects.filter(name=user.username), pk=arguments["club"])
    return {"view": SimpleNamespace(kwargs={"club_pk": club.pk})}


CLUB_POSTS_BY_CALLER = CLUB_POSTS.derive(
    context_arguments=ContextArguments(
        parameters=Parameters.of(Parameter("club", "integer", required=True)),
        build=club_view,
    )
)
# --8<-- [end:copy]
