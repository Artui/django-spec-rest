from __future__ import annotations

import asyncio
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import RequestFactory
from django_service_specs import (
    ActingFor,
    Impersonating,
    NotPermitted,
    PoolSeeds,
    PrincipalUnavailable,
    ServiceSpec,
    dispatch,
)
from django_service_specs.dispatch.present import present
from rest_framework import serializers
from rest_framework.permissions import BasePermission

from django_spec_rest import offline_view
from django_spec_rest.service_specs.build_offline_context import build_offline_context
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from tests.impersonation import ALLOWED, ASKED, REFUSED, UNSET_POLICY, name_of
from tests.impersonation import people as _people

pytestmark = pytest.mark.django_db

SEEN: list[Any] = []


@pytest.fixture(autouse=True)
def people() -> tuple[User, User]:
    SEEN.clear()
    ASKED.clear()
    return _people()


class _Asked(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        SEEN.append((name_of(request.user), name_of(view.request.user)))
        return True


class _IsCustomer(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        return name_of(request.user) == "customer"


def _ran(*, user: Any, impersonator: Any, request: Any, view: Any) -> Any:
    SEEN.append(tuple(map(name_of, (user, impersonator, request.user, view.request.user))))


_SPEC = ServiceSpec(service=_ran, permissions=(DRFPermissionCheck([_Asked]),))


def _dispatched(context: Any, spec: Any = _SPEC) -> Any:
    return dispatch(
        spec,
        principal=context.user,
        arguments={},
        call_context={"request": context.request, "view": context.view},
    )


class TestAnImpersonation:
    @pytest.mark.parametrize("arrived_on", [None, RequestFactory().get("/")])
    @ALLOWED
    def test_its_subject_is_the_request_s_user_and_the_call_names_the_actor(
        self, people: tuple[User, User], arrived_on: Any
    ) -> None:
        principal = Impersonating(*people)

        context = build_offline_context(principal, http_request=arrived_on)
        _dispatched(context)

        assert context.user is principal
        assert context.request.user is context.request._request.user is people[1]
        assert asyncio.run(context.request.auser()) is people[1]
        assert SEEN == [
            ("customer", "customer"),
            ("customer", "agent", "customer", "customer"),
        ]
        assert ASKED == [("agent", "customer")] * 2

    @pytest.mark.parametrize("policy", [UNSET_POLICY, REFUSED], ids=["no policy", "a refusing one"])
    def test_one_the_policy_refuses_builds_nothing(
        self, people: tuple[User, User], policy: Any
    ) -> None:
        with policy, pytest.raises(NotPermitted):
            build_offline_context(Impersonating(*people))

    @pytest.mark.parametrize("inactive", [0, 1], ids=["actor", "subject"])
    @ALLOWED
    def test_a_deactivated_person_is_refused(
        self, people: tuple[User, User], inactive: int
    ) -> None:
        people[inactive].is_active = False

        with pytest.raises(PrincipalUnavailable):
            build_offline_context(Impersonating(*people))

    @ALLOWED
    def test_the_drf_classes_judge_the_subject_with_no_request_at_all(
        self, people: tuple[User, User]
    ) -> None:
        agent, customer = people
        spec = ServiceSpec(service=lambda: "ran", permissions=(DRFPermissionCheck([_IsCustomer]),))

        assert dispatch(spec, principal=Impersonating(agent, customer), arguments={}).value == "ran"
        with pytest.raises(NotPermitted):
            dispatch(spec, principal=agent, arguments={})


class TestAChain:
    def test_it_is_the_request_s_user_whole_and_each_link_is_asked(
        self, people: tuple[User, User]
    ) -> None:
        chain = ActingFor(people)

        context = build_offline_context(chain)
        _dispatched(context)

        assert context.user is context.request.user is context.request._request.user is chain
        both = "agent>customer"
        assert [("agent", "agent"), ("customer", "customer"), (both, None, both, both)] == SEEN

    @pytest.mark.parametrize("inactive", [0, 1], ids=["actor", "requester"])
    def test_a_deactivated_link_is_refused_at_the_call(
        self, people: tuple[User, User], inactive: int
    ) -> None:
        people[inactive].is_active = False
        context = build_offline_context(ActingFor(people))

        with pytest.raises(PrincipalUnavailable):
            _dispatched(context)
        assert SEEN == []


class TestTheSeededView:
    """``offline_view()``, as a tool mount registers it."""

    @staticmethod
    def _call(principal: Any) -> None:
        captured: list[Any] = []

        def captures(user: Any) -> dict[str, Any]:
            captured.append(name_of(user))
            return {}

        def ran(*, view: Any, impersonator: Any) -> None:
            SEEN.append((name_of(view.request.user), name_of(impersonator), *captured))

        dispatch(
            ServiceSpec(service=ran, permissions=(DRFPermissionCheck([_Asked]),)),
            principal=principal,
            arguments={},
            pool_seeds=PoolSeeds().extend(view=offline_view(kwargs=captures)),
        )

    @ALLOWED
    def test_an_impersonation_seats_its_subject(self, people: tuple[User, User]) -> None:
        self._call(Impersonating(*people))

        assert SEEN == [("customer", "customer"), ("customer", "agent", "customer")]

    def test_a_chain_is_asked_link_by_link(self, people: tuple[User, User]) -> None:
        self._call(ActingFor(people))

        assert SEEN == [
            ("agent", "agent"),
            ("customer", "customer"),
            ("agent>customer", None, "agent>customer"),
        ]


class _Named(serializers.Serializer):
    name = serializers.SerializerMethodField()
    sent = serializers.CharField(write_only=True)

    def get_name(self, instance: Any) -> str:
        return self.context["shown_by"]


@pytest.mark.parametrize("carried", [True, False], ids=["with a request", "without one"])
@ALLOWED
def test_a_context_provider_naming_impersonator_is_handed_the_actor(
    people: tuple[User, User], carried: bool
) -> None:
    """Both seats' providers, off HTTP."""

    def provider(*, user: Any, impersonator: Any) -> dict[str, Any]:
        SEEN.append((name_of(user), name_of(impersonator)))
        return {"shown_by": name_of(impersonator)}

    spec = ServiceSpec(
        service=lambda: object(),
        permissions=(DRFPermissionCheck([]),),
        validator=SerializerValidator(_Named, serializer_context=provider),
        presenter=SerializerPresenter(_Named, serializer_context=provider),
    )
    principal = Impersonating(*people)
    context = build_offline_context(principal)
    call_context = {"request": context.request, "view": context.view} if carried else {}

    result = dispatch(spec, principal=principal, arguments={"sent": "x"}, call_context=call_context)
    assert present(spec, result) == {"name": "agent"}
    assert set(SEEN) == {("customer", "agent")}
