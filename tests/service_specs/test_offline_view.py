from __future__ import annotations

from typing import Any, TypedDict

import pytest
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django.test import RequestFactory
from django_service_specs import (
    NotPermitted,
    Parameter,
    Parameters,
    PoolSeeds,
    ServiceSpec,
    Unrestricted,
    dispatch,
)
from rest_framework.permissions import BasePermission

from django_spec_rest import offline_view
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.types.offline_service_view import OfflineServiceView

pytestmark = pytest.mark.django_db

_SEEN: list[tuple[str, Any]] = []


def _club(*, request: Any) -> dict[str, Any]:
    return {} if request is None else {"club_pk": request.headers.get("X-Club")}


class IsClubMember(BasePermission):
    message = "Not a member of this club."

    def has_permission(self, request: Any, view: Any) -> bool:
        _SEEN.append(("check", view))
        return request.user.username == f"member-of-{view.kwargs.get('club_pk')}"


class _Club(TypedDict):
    club_pk: str


def _club_of(view: Any, request: Any) -> _Club:
    _SEEN.append(("provider", view))
    return {"club_pk": view.kwargs["club_pk"]}


def _tool_action(view: Any, request: Any) -> _Club:
    _SEEN.append(("action", view.action))
    return {"club_pk": view.kwargs["club_pk"]}


def _club_name(*, club_pk: str) -> str:
    return f"club {club_pk}"


SPEC = ServiceSpec(
    service=_club_name,
    kwargs=_club_of,
    permissions=(DRFPermissionCheck([IsClubMember]),),
)
ACTION_SPEC = ServiceSpec(service=_club_name, kwargs=_tool_action, permissions=(Unrestricted(),))
VIEW = offline_view(kwargs=_club)


@pytest.fixture(autouse=True)
def seen() -> Any:
    _SEEN.clear()
    yield _SEEN
    _SEEN.clear()


def _request(club: str) -> HttpRequest:
    return RequestFactory().get("/mcp/", HTTP_X_CLUB=club)


def _mcp_mount(user: User, request: HttpRequest | None, spec: Any = SPEC, **arguments: Any) -> Any:
    seeds = PoolSeeds().extend(view=VIEW)
    context = {"request": request, "action": "club_name"}
    return dispatch(
        spec, principal=user, arguments=arguments, pool_seeds=seeds, call_context=context
    )


def _agents_mount(
    user: User, request: HttpRequest | None, spec: Any = SPEC, **arguments: Any
) -> Any:
    context = {"request": request, "view": None, "action": "club_name"}
    seeds = PoolSeeds().extend(request=lambda: context["request"], view=VIEW)
    return dispatch(
        spec, principal=user, arguments=arguments, pool_seeds=seeds, call_context=context
    )


MOUNTS = pytest.mark.parametrize("mount", [_mcp_mount, _agents_mount], ids=["mcp", "agents"])


@MOUNTS
def test_a_member_of_the_club_the_request_names_is_admitted(mount: Any) -> None:
    user = User.objects.create(username="member-of-7")
    assert mount(user, _request("7")).value == "club 7"


@MOUNTS
def test_a_caller_of_another_club_is_refused(mount: Any) -> None:
    user = User.objects.create(username="member-of-7")
    with pytest.raises(NotPermitted, match="Not a member of this club."):
        mount(user, _request("8"))


@MOUNTS
def test_the_provider_reading_the_view_is_handed_the_view_the_check_asked(mount: Any) -> None:
    mount(User.objects.create(username="member-of-7"), _request("7"))
    views = {stage: view for stage, view in _SEEN}
    assert isinstance(views["check"], OfflineServiceView)
    assert views["provider"] is views["check"]


@MOUNTS
def test_the_view_s_action_is_the_tool_s_name(mount: Any) -> None:
    mount(User.objects.create(username="member-of-7"), _request("7"), ACTION_SPEC)
    assert ("action", "club_name") in _SEEN


@MOUNTS
def test_a_call_without_the_header_or_a_request_is_refused_not_raised(mount: Any) -> None:
    user = User.objects.create(username="member-of-7")
    for request in (RequestFactory().get("/mcp/"), None):
        with pytest.raises(NotPermitted, match="Not a member of this club."):
            mount(user, request)


def test_action_overrides_the_call_s_action() -> None:
    user = User.objects.create(username="u")
    view = offline_view(action="fixed")(user=user, call_context={"action": "club_name"})
    assert view.action == "fixed"


def test_the_view_carries_the_principal_the_action_and_the_call_s_request() -> None:
    user = User.objects.create(username="u")
    request = _request("7")
    view = offline_view(kwargs=_club, action="list_members")(user=user, request=request)
    assert view.kwargs == {"club_pk": "7"}
    assert view.action == "list_members"
    assert view.request.user is user
    assert view.request.headers["X-Club"] == "7"


def test_with_no_kwargs_and_no_request_the_view_is_empty_and_offline() -> None:
    user = User.objects.create(username="u")
    view = offline_view()(user=user)
    assert (view.kwargs, view.action, view.request.user) == ({}, None, user)


def test_kwargs_is_handed_only_the_names_it_declares() -> None:
    user = User.objects.create(username="u")
    by_user = offline_view(kwargs=lambda *, user: {"owner": user.username})
    catch_all = offline_view(kwargs=lambda **pool: {"names": sorted(pool)})
    assert by_user(user=user, request=None).kwargs == {"owner": "u"}
    assert catch_all(user=user, request=None).kwargs == {"names": ["request", "user"]}


async def _async_kwargs(*, request: Any) -> dict[str, Any]:
    return {}


class _AsyncCallable:
    async def __call__(self, *, request: Any) -> dict[str, Any]:
        return {}


@pytest.mark.parametrize("kwargs", [_async_kwargs, _AsyncCallable()], ids=["def", "callable"])
def test_an_async_kwargs_is_refused_when_built(kwargs: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match="is async"):
        offline_view(kwargs=kwargs)


def _tenant_scoped(*, tenant: str) -> dict[str, Any]:
    return {}


def _positional_user(user: Any, /) -> dict[str, Any]:
    return {}


@pytest.mark.parametrize("kwargs", [_tenant_scoped, _positional_user], ids=["seed", "positional"])
def test_a_kwargs_asking_for_what_no_call_fills_is_refused_when_built(kwargs: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match="which no call fills"):
        offline_view(kwargs=kwargs)


def test_a_name_with_a_default_or_a_catch_all_is_accepted() -> None:
    user = User.objects.create(username="u")
    view = offline_view(kwargs=lambda *args, tenant="t", **pool: {"tenant": tenant})
    assert view(user=user).kwargs == {"tenant": "t"}


class _InProjectSeven(BasePermission):
    """Admits project 7, and treats a route that captured no project as unscoped."""

    def has_permission(self, request: Any, view: Any) -> bool:
        return view.kwargs.get("project_pk") in (None, 7)


def _project_name(*, project_pk: int) -> str:
    return f"project {project_pk}"


@MOUNTS
def test_an_argument_named_in_route_reads_scopes_the_check_beside_a_seeded_view(mount: Any) -> None:
    spec = ServiceSpec(
        service=_project_name,
        reads=Parameters.of(Parameter("project_pk", "integer", required=True)),
        permissions=(DRFPermissionCheck([_InProjectSeven], route_reads=["project_pk"]),),
    )
    user = User.objects.create(username="someone")

    assert mount(user, None, spec, project_pk=7).value == "project 7"
    with pytest.raises(NotPermitted):
        mount(user, None, spec, project_pk=8)
