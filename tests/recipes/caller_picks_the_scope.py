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
    ServiceSpec,
)
from rest_framework import serializers
from rest_framework.permissions import BasePermission

from django_spec_rest import SelectorListView, ServiceCreateView
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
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


def new_club_post(*, data: dict[str, Any], club_pk: int) -> Post:
    return Post.objects.create(title=data["title"], author_id=club_pk)


NEW_CLUB_POST = ServiceSpec(
    service=new_club_post,
    kwargs=scope,
    validator=SerializerValidator(PostRow),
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


CLUB = ContextArguments(
    parameters=Parameters.of(Parameter("club", "integer", required=True)),
    build=club_view,
)
CLUB_POSTS_BY_CALLER = CLUB_POSTS.derive(context_arguments=CLUB)
NEW_CLUB_POST_BY_CALLER = NEW_CLUB_POST.derive(context_arguments=CLUB)
# --8<-- [end:copy]


# --8<-- [start:route]
class ClubPostsByCallerView(SelectorListView):
    spec = CLUB_POSTS_BY_CALLER


class NewClubPostByCallerView(ServiceCreateView):
    spec = NEW_CLUB_POST_BY_CALLER


# --8<-- [end:route]
