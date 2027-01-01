from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django.db.models import QuerySet
from django_service_specs import Parameter, Parameters, SelectorKind, SelectorSpec
from rest_framework import serializers
from rest_framework.permissions import BasePermission

from django_spec_rest import offline_view
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from tests.testapp.models import Author, Post


class PostRow(serializers.Serializer):
    title = serializers.CharField()


# --8<-- [start:spec]
class IsClubMember(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        return Author.objects.filter(pk=view.kwargs["club_pk"], name=request.user.username).exists()


def club_post(*, club_pk: int, pk: int) -> QuerySet[Post]:
    return Post.objects.filter(author=club_pk, pk=pk)


CLUB_POST = SelectorSpec(
    kind=SelectorKind.RETRIEVE,
    selector=club_post,
    reads=Parameters.of(
        Parameter("club_pk", "integer", required=True),
        Parameter("pk", "integer", required=True),
    ),
    permissions=(DRFPermissionCheck([IsClubMember], route_reads=["club_pk", "pk"]),),
    presenter=SerializerPresenter(PostRow),
)
# --8<-- [end:spec]


# --8<-- [start:wrong]
def view_of_what_was_sent(sent: Mapping[str, Any]) -> Any:
    # Wrong: the model picks the club the check asks about.
    return offline_view(kwargs=lambda: {"club_pk": sent["club_pk"]})


# --8<-- [end:wrong]


# --8<-- [start:right]
def view_of_the_bound_club(club_pk: int) -> Any:
    # Right: the club the server bound, which the call uses too.
    return offline_view(kwargs=lambda: {"club_pk": club_pk})


# Right as well: no club here, so the check reads it from the call's arguments.
VIEW_WITHOUT_THE_CLUB = offline_view()
# --8<-- [end:right]
