from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.http import HttpRequest
from django.test import RequestFactory
from django_service_specs import (
    AllOf,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
)
from django_service_specs.authorization.not_permitted import NotPermitted as KernelNotPermitted
from django_service_specs.authorization.permission_check_denied import PermissionCheckDenied
from django_service_specs.dispatch.authorize import authorize
from django_service_specs.dispatch.authorize_target import authorize_target
from django_service_specs.dispatch.dispatch import dispatch
from django_service_specs.specs.kernel_spec import kernel_spec
from rest_framework.authentication import BasicAuthentication
from rest_framework.exceptions import NotAuthenticated, PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from django_spec_rest.service_specs.build_offline_context import build_offline_context
from django_spec_rest.service_specs.drf_not_authenticated import DRFNotAuthenticated
from django_spec_rest.service_specs.drf_not_permitted import DRFNotPermitted
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.drf_permission_check_denied import DRFPermissionCheckDenied
from django_spec_rest.service_specs.drf_permission_check_not_authenticated import (
    DRFPermissionCheckNotAuthenticated,
)
from django_spec_rest.types.offline_service_view import OfflineServiceView
from tests.testapp.models import Post

_SEEN: list[dict[str, Any]] = []
_READS = ("project_pk", "pk")
_PK = Parameters.of(Parameter("pk", "integer", required=True))


class _OnlySeven(BasePermission):
    """Admits the call whose route captured ``pk`` 7, as a nested-route permission does."""

    message = "Only row seven."
    code = "not_seven"

    def has_permission(self, request: Any, view: Any) -> bool:
        return view.kwargs.get("pk") == 7


class _Records(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        _SEEN.append(
            {
                "kwargs": dict(view.kwargs),
                "query": dict(request.query_params.lists()),
                "user": request.user,
                "action": view.action,
            }
        )
        return True


class _NoObjects(BasePermission):
    def has_object_permission(self, request: Any, view: Any, obj: Any) -> bool:
        return False


class _RaisesOnAnyObject(BasePermission):
    def has_object_permission(self, request: Any, view: Any, obj: Any) -> bool:
        raise AssertionError(f"asked about {obj!r}, which DRF never asks about")


def _check(*classes: type[BasePermission], route_reads: tuple[str, ...] = ()) -> Any:
    return (DRFPermissionCheck(classes, route_reads=route_reads),)


def _lookup(*, pk: int) -> Any:
    return Post.objects.filter(pk=pk).first()


def _update(*, instance: Any) -> Any:
    return instance


def _create() -> dict[str, bool]:
    return {"created": True}


def _retrieve(*classes: type[BasePermission], route: bool = True) -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=_lookup,
        reads=_PK,
        permissions=_check(*classes, route_reads=("pk",) if route else ()),
    )


@pytest.fixture(autouse=True)
def _clear() -> None:
    _SEEN.clear()


def _recorded() -> dict[str, Any]:
    (seen,) = _SEEN
    return seen


class TestTheRouteIsFilledBeforeTheClassLevelCheck:
    def test_a_class_reading_view_kwargs_sees_the_route_read(self) -> None:
        spec = ServiceSpec(
            service=_update,
            instance_selector_spec=_retrieve().derive(permissions=None),
            permissions=_check(_OnlySeven, route_reads=("pk",)),
        )

        authorize(spec, AnonymousUser(), arguments={"pk": 7})
        with pytest.raises(DRFNotPermitted):
            authorize(spec, AnonymousUser(), arguments={"pk": 8})

    def test_an_argument_the_check_names_no_route_read_for_is_not_its_route(self) -> None:
        spec = _retrieve(_Records, route=False)

        authorize(spec, AnonymousUser(), arguments={"pk": 3})

        assert _recorded()["kwargs"] == {}
        assert _recorded()["query"] == {}

    def test_a_route_read_the_call_left_out_is_absent(self) -> None:
        authorize(_retrieve(_Records), AnonymousUser(), arguments={})

        assert _recorded()["kwargs"] == {}

    def test_no_arguments_fills_nothing(self) -> None:
        spec = ServiceSpec(service=_create, permissions=_check(_Records, route_reads=("pk",)))

        authorize(spec, AnonymousUser())

        assert _recorded()["kwargs"] == {}

    def test_the_principal_is_the_request_s_user(self) -> None:
        principal = AnonymousUser()

        authorize(ServiceSpec(service=_create, permissions=_check(_Records)), principal)

        assert _recorded()["user"] is principal


class TestARefusal:
    def test_carries_the_class_s_message_and_code_as_both_bases(self) -> None:
        with pytest.raises(DRFNotPermitted) as refused:
            authorize(_retrieve(_OnlySeven), AnonymousUser(), arguments={"pk": 1})

        assert isinstance(refused.value, KernelNotPermitted)
        assert isinstance(refused.value, PermissionDenied)
        assert refused.value.message == "Only row seven."
        assert refused.value.get_codes() == "not_seven"

    def test_the_first_refusing_class_answers_and_the_rest_are_not_asked(self) -> None:
        with pytest.raises(DRFNotPermitted):
            authorize(_retrieve(_OnlySeven, _Records), AnonymousUser(), arguments={"pk": 1})

        assert _SEEN == []

    @pytest.mark.django_db
    def test_a_drf_permission_denied_raised_by_a_class_leaves_dispatch_as_not_permitted(
        self,
    ) -> None:
        # A class that raises its refusal rather than returning ``False`` is a
        # fault off DRF unless the check translates it.
        class _Raises(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                raise PermissionDenied("Not on Sundays.", code="sunday")

        spec = ServiceSpec(service=_create, permissions=_check(_Raises))

        with pytest.raises(KernelNotPermitted) as refused:
            dispatch(spec, principal=AnonymousUser(), arguments={})

        assert isinstance(refused.value, DRFNotPermitted)
        assert refused.value.message == "Not on Sundays."
        assert refused.value.get_codes() == "sunday"

    @pytest.mark.django_db
    def test_a_drf_not_authenticated_leaves_dispatch_as_drf_s_401_twin(self) -> None:
        class _Anonymous(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                raise NotAuthenticated()

        spec = ServiceSpec(service=_create, permissions=_check(_Anonymous))

        with pytest.raises(DRFNotAuthenticated):
            dispatch(spec, principal=AnonymousUser(), arguments={})


@pytest.mark.django_db
class TestTheObjectCheck:
    def test_a_model_row_is_asked_about(self) -> None:
        post = Post.objects.create(title="t")

        with pytest.raises(DRFNotPermitted):
            dispatch(_retrieve(_NoObjects), principal=AnonymousUser(), arguments={"pk": post.pk})

    def test_a_model_row_every_class_admits_is_returned(self) -> None:
        post = Post.objects.create(title="t")

        result = dispatch(_retrieve(_Records), principal=AnonymousUser(), arguments={"pk": post.pk})

        assert result.value == post

    def test_a_target_that_is_no_model_is_not_asked_about(self) -> None:
        spec = SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=lambda *, pk: {"pk": pk},
            reads=_PK,
            permissions=_check(_NoObjects),
        )

        result = dispatch(spec, principal=AnonymousUser(), arguments={"pk": 2})

        assert result.value == {"pk": 2}


@pytest.mark.django_db
class TestTheScopeCheck:
    def test_a_create_is_never_asked_about_an_object(self) -> None:
        spec = ServiceSpec(service=_create, permissions=_check(_RaisesOnAnyObject))

        result = dispatch(spec, principal=AnonymousUser(), arguments={})

        assert result.value == {"created": True}

    def test_a_collection_is_never_asked_about_an_object(self) -> None:
        Post.objects.create(title="t")
        spec = ServiceSpec(
            service=lambda *, collection: collection.count(),
            collection_selector_spec=SelectorSpec(
                kind=SelectorKind.LIST,
                selector=lambda: Post.objects.all(),
            ),
            permissions=_check(_RaisesOnAnyObject),
        )

        result = dispatch(spec, principal=AnonymousUser(), arguments={})

        assert result.value == 1


_ASKED: list[tuple[Any, Any]] = []


class _Pairs(BasePermission):
    """Records the request and view each question was asked against."""

    def has_permission(self, request: Any, view: Any) -> bool:
        _ASKED.append((request, view))
        return True

    def has_object_permission(self, request: Any, view: Any, obj: Any) -> bool:
        _ASKED.append((request, view))
        return True


def _asked() -> tuple[Any, Any]:
    (pair,) = _ASKED
    _ASKED.clear()
    return pair


def _real_pair(name: str) -> tuple[Any, Any]:
    """A request and a view standing for ones a transport carries, told apart by ``action``."""
    request = build_offline_context(AnonymousUser()).request
    return request, SimpleNamespace(request=request, kwargs={}, action=name)


def _offline_view(**kwargs: Any) -> OfflineServiceView:
    return build_offline_context(AnonymousUser(), action="role", kwargs=kwargs).view


class TestTheCallsRequestAndView:
    """The request and view the call's context carries, before an offline pair."""

    @pytest.fixture(autouse=True)
    def _clear_asked(self) -> None:
        _ASKED.clear()

    def _spec(self, route_reads: tuple[str, ...] = ()) -> ServiceSpec:
        return ServiceSpec(service=_create, permissions=_check(_Pairs, route_reads=route_reads))

    def test_the_call_context_s_pair_is_asked(self) -> None:
        request, view = _real_pair("in-context")

        authorize(self._spec(), AnonymousUser(), call_context={"request": request, "view": view})

        assert _asked() == (request, view)

    def test_a_none_in_the_call_context_falls_through_to_an_offline_pair(self) -> None:
        principal = AnonymousUser()

        authorize(
            self._spec(("pk",)),
            principal,
            arguments={"pk": 4},
            call_context={"request": None, "view": None, "format": None, "action": None},
        )

        request, view = _asked()
        assert request.user is principal
        assert view.kwargs == {"pk": 4}

    def test_a_view_alone_is_asked_beside_an_offline_request_for_the_principal(self) -> None:
        principal = AnonymousUser()
        _, view = _real_pair("role")

        authorize(self._spec(), principal, call_context={"request": None, "view": view})

        request, asked_view = _asked()
        assert asked_view is view
        assert request.user is principal

    def test_a_request_alone_is_asked_beside_an_offline_view_carrying_the_route(self) -> None:
        request, _ = _real_pair("arrived-on")

        authorize(
            self._spec(("pk",)),
            AnonymousUser(),
            arguments={"pk": 4},
            call_context={"request": request},
        )

        asked_request, view = _asked()
        assert asked_request is request
        assert view.kwargs == {"pk": 4}

    @pytest.mark.django_db
    def test_the_object_check_is_asked_against_the_call_s_pair(self) -> None:
        post = Post.objects.create(title="t")
        request, view = _real_pair("in-context")
        spec = _retrieve(_Pairs)
        # Minted for this very spec, which the check is asked about again.
        grant = authorize(spec, AnonymousUser(), arguments={"pk": post.pk})
        _ASKED.clear()

        authorize_target(
            spec,
            AnonymousUser(),
            post,
            grant=grant,
            arguments={"pk": post.pk},
            call_context={"request": request, "view": view},
        )

        assert _asked() == (request, view)

    def test_the_offline_view_s_action_is_the_operation_s_name(self) -> None:
        # The kernel's dispatch builds no DRF view; the operation is named in the context instead.
        authorize(self._spec(), AnonymousUser(), call_context={"view": None, "action": "publish"})

        _, view = _asked()
        assert view.action == "publish"

    @pytest.mark.django_db
    def test_a_class_branching_on_view_action_off_http_reads_the_operation_s_name(
        self,
    ) -> None:
        class _OnlyPublish(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                return view.action == "publish"

        spec = ServiceSpec(service=_create, permissions=_check(_OnlyPublish))

        dispatch(spec, principal=AnonymousUser(), arguments={}, call_context={"action": "publish"})
        with pytest.raises(DRFNotPermitted):
            dispatch(
                spec, principal=AnonymousUser(), arguments={}, call_context={"action": "archive"}
            )

    def test_an_offline_view_beside_a_carried_request_takes_the_action_too(self) -> None:
        request, _ = _real_pair("arrived-on")

        authorize(
            self._spec(), AnonymousUser(), call_context={"request": request, "action": "publish"}
        )

        asked_request, view = _asked()
        assert asked_request is request
        assert view.action == "publish"

    @pytest.mark.parametrize("action", ["", 5], ids=["empty", "not-a-string"])
    def test_an_action_that_is_no_name_leaves_the_offline_view_s_as_it_was(
        self, action: Any
    ) -> None:
        authorize(self._spec(), AnonymousUser(), call_context={"action": action})

        _, view = _asked()
        assert view.action is None

    def test_a_carried_view_s_action_is_never_overwritten(self) -> None:
        request, view = _real_pair("role")

        authorize(
            self._spec(),
            AnonymousUser(),
            call_context={"request": request, "view": view, "action": "publish"},
        )

        assert _asked()[1].action == "role"

    def test_a_carried_django_request_is_wrapped_with_an_empty_query_string(self) -> None:
        # The arrived-on request's query string is its endpoint's, not this operation's.
        principal = AnonymousUser()
        arrived = RequestFactory().get("/chat/", {"thread": "7"})

        authorize(
            self._spec(),
            principal,
            arguments={},
            call_context={"request": arrived, "view": None, "action": "publish"},
        )

        request, view = _asked()
        assert isinstance(request, Request)
        assert dict(request.query_params.lists()) == {}
        assert request.user is principal
        assert view.request is request
        assert view.action == "publish"
        assert dict(arrived.GET.lists()) == {"thread": ["7"]}

    def test_a_carried_django_request_is_wrapped_beside_a_carried_view(self) -> None:
        principal = AnonymousUser()
        arrived = RequestFactory().get("/chat/")
        arrived.user = "arrived-user"
        carried_view = APIView()
        carried_view.action = "publish"
        carried_view.kwargs = {}

        authorize(
            self._spec(),
            principal,
            arguments={},
            call_context={"request": arrived, "view": carried_view},
        )

        request, view = _asked()
        assert isinstance(request, Request)
        assert not isinstance(request, HttpRequest)
        assert request.user is principal
        assert view is carried_view


class _UnscopedMeansAllow(BasePermission):
    """Admits project 7, and any call whose route captured no project."""

    def has_permission(self, request: Any, view: Any) -> bool:
        return view.kwargs.get("project_pk") in (None, 7)

    def has_object_permission(self, request: Any, view: Any, obj: Any) -> bool:
        return self.has_permission(request, view)


class TestACarriedOfflineViewIsFilledFromRouteReads:
    """``route_reads`` reaches a carried stand-in view as it does the one the check builds."""

    def _ask(
        self, permission: type[BasePermission], arguments: dict[str, Any] | None, **context: Any
    ) -> None:
        spec = ServiceSpec(service=_create, permissions=_check(permission, route_reads=_READS))
        authorize(spec, AnonymousUser(), arguments=arguments, call_context=context)

    @pytest.mark.parametrize("carries", [False, True], ids=["no-view", "offline-view"])
    def test_a_class_admitting_an_unscoped_call_refuses_the_other_project(
        self, carries: bool
    ) -> None:
        context = {"view": _offline_view()} if carries else {}

        self._ask(_UnscopedMeansAllow, {"project_pk": 7}, **context)
        with pytest.raises(DRFNotPermitted):
            self._ask(_UnscopedMeansAllow, {"project_pk": 8}, **context)

    def test_the_object_check_reads_the_same_captures(self) -> None:
        check = DRFPermissionCheck([_UnscopedMeansAllow], route_reads=_READS)

        with pytest.raises(DRFNotPermitted):
            check.has_object_permission(
                AnonymousUser(), None, Post(), arguments={"project_pk": 8}, view=_offline_view()
            )

    def test_a_value_on_the_carried_view_wins_and_the_view_is_not_changed(self) -> None:
        _ASKED.clear()
        view = _offline_view(project_pk=None, club_pk=3)

        self._ask(_Pairs, {"project_pk": 8, "pk": 4, "title": "t"}, request=view.request, view=view)

        request, asked = _asked()
        assert asked.kwargs == {"project_pk": None, "club_pk": 3, "pk": 4}
        assert (asked.action, asked.request, request) == ("role", view.request, view.request)
        assert view.kwargs == {"project_pk": None, "club_pk": 3}

    @pytest.mark.parametrize(
        "arguments",
        [None, {"title": "t"}, {"project_pk": 8, "pk": 4}],
        ids=["none", "other", "set"],
    )
    def test_a_view_missing_nothing_the_call_carries_is_asked_itself(
        self, arguments: dict[str, Any] | None
    ) -> None:
        _ASKED.clear()
        view = _offline_view(project_pk=7, pk=1)

        self._ask(_Pairs, arguments, view=view)

        assert _asked()[1] is view

    def test_a_real_drf_view_is_asked_as_it_is(self) -> None:
        _ASKED.clear()
        view: Any = APIView()
        view.kwargs = {}

        self._ask(_Pairs, {"project_pk": 8}, view=view)

        assert _asked()[1] is view
        assert view.kwargs == {}


@pytest.mark.django_db
class TestRequestAuth:
    """A wrapped or offline request's ``auth`` is ``None``, set without DRF's authenticators."""

    @pytest.fixture
    def principal(self) -> User:
        return User.objects.create(username="signed-in")

    def _reads_auth_first(self) -> tuple[type[BasePermission], list[Any]]:
        seen: list[Any] = []

        class _ReadsAuthFirst(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                seen.append(request.auth)
                seen.append(request.user)
                return request.user.is_authenticated

        return _ReadsAuthFirst, seen

    def test_a_class_reading_auth_first_still_sees_the_principal(self, principal: User) -> None:
        permission, seen = self._reads_auth_first()
        spec = ServiceSpec(service=_create, permissions=_check(permission))

        dispatch(spec, principal=principal, arguments={})

        assert seen == [None, principal]

    def test_on_a_wrapped_django_request_too(self, principal: User) -> None:
        permission, seen = self._reads_auth_first()
        arrived = RequestFactory().get("/chat/")
        spec = ServiceSpec(service=_create, permissions=_check(permission))

        dispatch(spec, principal=principal, arguments={}, call_context={"request": arrived})

        assert seen == [None, principal]
        # The ``auth`` written lands on the wrapped copy alone.
        assert not hasattr(arrived, "auth")


def _unauthenticated_request() -> Request:
    request = Request(RequestFactory().get("/"), authenticators=[BasicAuthentication()])
    request.user = AnonymousUser()
    return request


@pytest.mark.django_db
class TestADenialCarriesItsStage:
    def test_a_class_level_refusal_is_the_caller_stage(self) -> None:
        spec = ServiceSpec(service=_create, permissions=_check(_OnlySeven))

        with pytest.raises(PermissionCheckDenied) as refused:
            dispatch(spec, principal=AnonymousUser(), arguments={})

        assert type(refused.value) is DRFPermissionCheckDenied
        assert refused.value.stage == "caller"
        assert refused.value.check is spec.permissions[0]
        assert refused.value.spec is kernel_spec(spec)
        assert (refused.value.message, refused.value.get_codes()) == (
            "Only row seven.",
            "not_seven",
        )

    def test_inside_a_combinator_the_check_is_the_drf_check_itself(self) -> None:
        inner = DRFPermissionCheck([_OnlySeven])
        spec = ServiceSpec(service=_create, permissions=(AllOf(inner),))

        with pytest.raises(DRFPermissionCheckDenied) as refused:
            dispatch(spec, principal=AnonymousUser(), arguments={})

        assert refused.value.check is inner
        assert refused.value.stage == "caller"

    def test_an_object_level_refusal_is_the_target_stage(self) -> None:
        post = Post.objects.create(title="t")
        spec = _retrieve(_NoObjects)

        with pytest.raises(PermissionCheckDenied) as refused:
            dispatch(spec, principal=AnonymousUser(), arguments={"pk": post.pk})

        assert type(refused.value) is DRFPermissionCheckDenied
        assert refused.value.stage == "target"
        assert refused.value.spec is kernel_spec(spec)

    def test_a_caller_nobody_authenticated_is_the_401_twin_with_its_stage(self) -> None:
        spec = ServiceSpec(service=_create, permissions=_check(_OnlySeven))
        context = {"request": _unauthenticated_request()}

        with pytest.raises(PermissionCheckDenied) as refused:
            dispatch(spec, principal=AnonymousUser(), arguments={}, call_context=context)

        assert type(refused.value) is DRFPermissionCheckNotAuthenticated
        assert refused.value.stage == "caller"
        assert refused.value.status_code == 401

    def test_an_unauthenticated_object_refusal_is_the_target_stage(self) -> None:
        post = Post.objects.create(title="t")
        context = {"request": _unauthenticated_request()}

        with pytest.raises(DRFPermissionCheckNotAuthenticated) as refused:
            dispatch(
                _retrieve(_NoObjects),
                principal=AnonymousUser(),
                arguments={"pk": post.pk},
                call_context=context,
            )

        assert refused.value.stage == "target"

    def test_a_refusal_the_class_raises_itself_carries_no_stage(self) -> None:
        class _Raises(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                raise PermissionDenied("Not on Sundays.")

        spec = ServiceSpec(service=_create, permissions=_check(_Raises))

        with pytest.raises(DRFNotPermitted) as refused:
            dispatch(spec, principal=AnonymousUser(), arguments={})

        assert not isinstance(refused.value, PermissionCheckDenied)
