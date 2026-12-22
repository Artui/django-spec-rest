from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpRequest
from django_service_specs import (
    ActingFor,
    NotPermitted,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    dispatch,
)
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import BasePermission
from rest_framework.request import Request

from django_spec_rest import (
    DiscriminatedAction,
    ServiceUpdateView,
    ServiceViewSet,
    service_action,
)
from django_spec_rest.service_specs.build_offline_context import build_offline_context
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.offline_view import offline_view
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from tests.impersonation import AsHeader, call, factory, name_of
from tests.impersonation import people as _people
from tests.testapp.models import Author

pytestmark = pytest.mark.django_db

CHAIN = {"X-User": "agent", "X-For": "customer"}
REFUSED: set[str] = set()
"""Whom the two classes refuse in the test running."""

ASKED: list[tuple[str, str | None, str | None]] = []
"""Each question a class was asked: its stage, ``request.user`` and ``view.request.user``."""


@pytest.fixture(autouse=True)
def people() -> tuple[User, User]:
    REFUSED.clear()
    ASKED.clear()
    return _people()


@pytest.fixture
def row() -> Author:
    return Author.objects.create(name="row")


def _asked(stage: str, request: Any, view: Any) -> None:
    ASKED.append((stage, name_of(request.user), name_of(view.request.user)))


class _ReadsRequest(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        _asked("class", request, view)
        return request.user.username not in REFUSED


class _ReadsView(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        _asked("class", request, view)
        return view.request.user.username not in REFUSED


class _ReadsRequestOfARow(BasePermission):
    def has_object_permission(self, request: Any, view: Any, obj: Any) -> bool:
        _asked("object", request, view)
        return request.user.username not in REFUSED


class _ReadsViewOfARow(BasePermission):
    def has_object_permission(self, request: Any, view: Any, obj: Any) -> bool:
        _asked("object", request, view)
        return view.request.user.username not in REFUSED


_CLASSES = [_ReadsRequest, _ReadsView, _ReadsRequestOfARow, _ReadsViewOfARow]
_STAGES = {
    _ReadsRequest: "class",
    _ReadsView: "class",
    _ReadsRequestOfARow: "object",
    _ReadsViewOfARow: "object",
}


def _touched() -> None:
    ASKED.append(("ran", None, None))


def _change(permission: Any) -> ServiceSpec:
    """An update whose spec asks ``permission`` of every link."""
    return ServiceSpec(
        service=_touched,
        permissions=(DRFPermissionCheck([permission]),),
        instance_selector_spec=SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=lambda *, pk: Author.objects.get(pk=pk),
            reads=Parameters.of(Parameter("pk", "integer", required=True)),
        ),
    )


def _view(permission: Any) -> Any:
    class _Update(AsHeader, ServiceUpdateView):
        spec = _change(permission)

    return _Update.as_view()


class TestThroughAMountedView:
    @pytest.mark.parametrize("permission", _CLASSES)
    @pytest.mark.parametrize("refused", ["agent", "customer"])
    def test_a_chain_with_a_link_the_class_refuses_is_refused(
        self, row: Author, permission: Any, refused: str
    ) -> None:
        REFUSED.add(refused)

        response = call(_view(permission), "put", {}, CHAIN, pk=row.pk)

        assert response.status_code == 403
        stage = _STAGES[permission]
        links = ["agent", "customer"] if refused == "customer" else ["agent"]
        assert [(stage, link, link) for link in links] == ASKED

    @pytest.mark.parametrize("permission", _CLASSES)
    def test_a_chain_whose_every_link_passes_runs(self, row: Author, permission: Any) -> None:
        response = call(_view(permission), "put", {}, CHAIN, pk=row.pk)

        assert response.status_code == 204, response.data
        stage = _STAGES[permission]
        asked = [question for question in ASKED if question[0] == stage]
        assert set(asked) == {(stage, "agent", "agent"), (stage, "customer", "customer")}
        assert ASKED[-1] == ("ran", None, None)

    @pytest.mark.parametrize("permission", _CLASSES)
    def test_the_live_request_and_view_keep_the_transport_s_user(
        self, row: Author, permission: Any
    ) -> None:
        response = call(_view(permission), "put", {}, CHAIN, pk=row.pk)

        assert (_STAGES[permission], "customer", "customer") in ASKED
        live = response.renderer_context["request"]
        assert name_of(live.user) == "agent"
        assert name_of(live._request.user) == "agent"
        assert name_of(response.request_seen.user) == "agent"
        assert name_of(response.renderer_context["view"].request.user) == "agent"
        assert live.auth == "token-agent"


def _carrying(user: User) -> tuple[Request, Any]:
    """A DRF request the transport authenticated ``user`` on, and the view it runs."""
    request = Request(factory.put("/", {}, format="json"), parsers=[JSONParser()])
    request.user = user
    return request, SimpleNamespace(request=request, kwargs={}, action=None)


class TestACarriedRequest:
    """Dispatch handed the live pair of a request whose user passes, as any transport may."""

    @pytest.mark.parametrize("permission", _CLASSES)
    @pytest.mark.parametrize("position", ["actor", "requester"])
    def test_the_link_that_is_not_its_user_is_refused(
        self, people: tuple[User, User], row: Author, permission: Any, position: str
    ) -> None:
        refused, passes = people if position == "actor" else reversed(people)
        REFUSED.add(refused.username)
        request, view = _carrying(passes)

        with pytest.raises(NotPermitted):
            dispatch(
                _change(permission),
                principal=ActingFor(people),
                arguments={"pk": row.pk},
                call_context={"request": request, "view": view},
            )

        assert ASKED[-1] == (_STAGES[permission], refused.username, refused.username)
        assert request.user is request._request.user is view.request.user is passes
        assert view.request is request

    @pytest.mark.parametrize("permission", [_ReadsRequest, _ReadsView])
    def test_one_principal_that_is_not_its_user_is_the_one_asked(
        self, people: tuple[User, User], permission: Any
    ) -> None:
        agent, customer = people
        REFUSED.add("customer")
        request, view = _carrying(agent)

        with pytest.raises(NotPermitted):
            DRFPermissionCheck([permission]).has_permission(
                customer, None, request=request, view=view
            )

    def test_its_own_user_is_asked_against_the_live_pair(self, people: tuple[User, User]) -> None:
        kept: list[Any] = []

        class _Keeps(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                kept.extend((request, view))
                return True

        request, view = _carrying(people[0])
        DRFPermissionCheck([_Keeps]).has_permission(people[0], None, request=request, view=view)

        assert kept[0] is request
        assert kept[1] is view

    @pytest.mark.parametrize("wrapped", [True, False])
    def test_a_view_holding_django_s_request_is_asked_as_the_link(
        self, people: tuple[User, User], wrapped: bool
    ) -> None:
        agent, customer = people
        plain: HttpRequest = factory.get("/")
        plain.user = agent
        request = build_offline_context(agent).request if wrapped else plain
        view = SimpleNamespace(request=plain, kwargs={})

        DRFPermissionCheck([_ReadsView]).has_permission(customer, None, request=request, view=view)

        assert ASKED == [("class", "customer", "customer")]
        assert plain.user is view.request.user is agent

    def test_a_view_with_no_request_is_left_as_it_is(self, people: tuple[User, User]) -> None:
        agent, customer = people
        kept: list[Any] = []

        class _Keeps(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                kept.extend((name_of(request.user), view))
                return True

        view = SimpleNamespace(kwargs={})
        request, _ = _carrying(agent)
        DRFPermissionCheck([_Keeps]).has_permission(customer, None, request=request, view=view)

        assert kept == ["customer", view]
        assert kept[1] is view

    def test_a_stand_in_request_is_copied_too(self, people: tuple[User, User]) -> None:
        agent, customer = people
        request = SimpleNamespace(user=agent)
        view = SimpleNamespace(request=request, kwargs={})

        DRFPermissionCheck([_ReadsRequest]).has_permission(
            customer, None, request=request, view=view
        )

        assert ASKED == [("class", "customer", "customer")]
        assert request.user is agent

    def test_the_offline_view_a_mount_seeds_is_asked_as_each_link(
        self, people: tuple[User, User], row: Author
    ) -> None:
        """``offline_view()`` answers a frozen view whose user is the whole chain."""
        chain = ActingFor(people)
        view = offline_view()(user=chain)

        dispatch(
            _change(_ReadsView),
            principal=chain,
            arguments={"pk": row.pk},
            call_context={"view": view},
        )

        assert ("class", "agent", "agent") in ASKED
        assert ("class", "customer", "customer") in ASKED
        assert view.request.user is chain

    def test_a_request_its_authenticator_forbids_is_the_kernel_s_refusal(
        self, people: tuple[User, User]
    ) -> None:
        """DRF's session authentication raises ``PermissionDenied`` for a failed CSRF check."""

        class _Forbids:
            def authenticate(self, request: Any) -> Any:
                raise PermissionDenied("CSRF Failed")

        request = Request(factory.get("/"), authenticators=[_Forbids()])
        view = SimpleNamespace(request=request, kwargs={})

        with pytest.raises(NotPermitted, match="CSRF Failed"):
            DRFPermissionCheck([_ReadsRequest]).has_permission(
                people[0], None, request=request, view=view
            )


class _Titled(serializers.Serializer):
    title = serializers.CharField()
    file = serializers.FileField(required=False)


class _ReadsTheBody(BasePermission):
    """Reads the body for the link that did not make the request, ahead of the live request."""

    def has_permission(self, request: Any, view: Any) -> bool:
        if name_of(request.user) == "customer":
            ASKED.append(("read", *sorted(self.read(request))))
        return True

    def read(self, request: Any) -> Any:
        return request.data


class _ReadsPost(_ReadsTheBody):
    def read(self, request: Any) -> Any:
        return request._request.POST


class _ReadsFiles(_ReadsTheBody):
    def read(self, request: Any) -> Any:
        return request._request.FILES


def _titled(*, data: Any) -> None:
    ASKED.append(("ran", data["title"], data["file"].read() if "file" in data else None))


class TestTheBodyIsReadOnce:
    """A discriminated action asks its variants' checks before anything has read the body."""

    @pytest.mark.parametrize(
        ("permission", "fmt", "read"),
        [
            (_ReadsTheBody, "json", ["title"]),
            (_ReadsTheBody, "multipart", ["file", "title"]),
            (_ReadsPost, "multipart", ["title"]),
            (_ReadsFiles, "multipart", ["file"]),
        ],
    )
    def test_a_class_reading_it_for_another_link_leaves_it_to_the_call(
        self, permission: Any, fmt: str, read: list[str]
    ) -> None:
        spec = ServiceSpec(
            service=_titled,
            permissions=(DRFPermissionCheck([permission]),),
            validator=SerializerValidator(_Titled),
        )

        class _Uploads(AsHeader, ServiceViewSet):
            parser_classes = [JSONParser, FormParser, MultiPartParser]

            @service_action(
                DiscriminatedAction(specs={"only": spec}, discriminator=lambda: "only"),
                methods=["post"],
            )
            def upload(self) -> None: ...

        sent: dict[str, Any] = {"title": "t"}
        if fmt == "multipart":
            sent["file"] = SimpleUploadedFile("a.txt", b"bytes")
        request = factory.post("/", sent, format=fmt, headers=CHAIN)

        response = _Uploads.as_view({"post": "upload"})(request)

        assert response.status_code < 300, response.data
        assert ASKED[-1] == ("ran", "t", b"bytes" if fmt == "multipart" else None)
        assert ASKED[0] == ("read", *read)
