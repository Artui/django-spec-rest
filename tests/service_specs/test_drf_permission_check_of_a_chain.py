from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpRequest
from django.http.request import RawPostDataException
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
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import BasePermission
from rest_framework.request import Request

from django_spec_rest import (
    DiscriminatedAction,
    ServiceCreateView,
    ServiceUpdateView,
    ServiceViewSet,
)
from django_spec_rest.service_specs.build_offline_context import build_offline_context
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.offline_view import offline_view
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from tests.impersonation import AsHeader, ByHeader, call, factory, name_of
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


class _StaffBehindAuth(BasePermission):
    """Reads ``request.auth`` first, as a scope check does."""

    def has_permission(self, request: Any, view: Any) -> bool:
        _ = request.auth
        return request.user.is_staff


class _ReadsAuthOfTheCustomer(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        if request.user.username == "customer":
            _asked(str(request.auth), request, view)
            assert request.successful_authenticator is None
        return request.user.username not in REFUSED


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

    def test_a_caller_nobody_authenticated_is_still_asked_to_sign_in(self) -> None:
        """Authentication ran and found nobody, so a link's copy keeps the challenge."""
        REFUSED.add("customer")

        class _Update(ServiceCreateView):
            authentication_classes = [ByHeader]
            permission_classes = []
            spec = ServiceSpec(service=_touched, permissions=(DRFPermissionCheck([_ReadsRequest]),))

            def get_principal(self, request: Any) -> Any:
                return ActingFor((User.objects.get(username="customer"), request.user))

        response = call(_Update.as_view(), "post", {}, {})

        assert response.status_code == 401
        assert response["WWW-Authenticate"] == "Token"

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


class TestAViewThatPutsTheUserThereItself:
    """Its ``perform_authentication`` leaves the request with no ``auth`` and no authenticator."""

    @staticmethod
    def _call(permission: Any, headers: dict[str, str]) -> Any:
        class _Sets(ServiceCreateView):
            authentication_classes = [ByHeader]
            permission_classes = []
            spec = ServiceSpec(service=_touched, permissions=(DRFPermissionCheck([permission]),))

            def perform_authentication(self, request: Any) -> None:
                request.user = User.objects.get(username="agent")

            def get_principal(self, request: Any) -> Any:
                return ActingFor((request.user, User.objects.get(username="customer")))

        return call(_Sets.as_view(), "post", {}, headers)

    @pytest.mark.parametrize(
        "headers",
        [{}, {"X-User": "agent"}, {"X-User": "customer"}],
        ids=["no header", "the same person", "another person"],
    )
    def test_a_link_the_class_refuses_is_refused(self, headers: dict[str, str]) -> None:
        REFUSED.add("customer")

        response = self._call(_ReadsRequest, headers)

        assert response.status_code == 403
        assert ASKED == [("class", "agent", "agent"), ("class", "customer", "customer")]
        live = response.renderer_context["request"]
        assert name_of(live.user) == name_of(live._request.user) == "agent"

    def test_a_link_s_copy_never_authenticates_the_live_request(self) -> None:
        """The header names another person, whom an authentication would put on the request."""
        response = self._call(_ReadsAuthOfTheCustomer, {"X-User": "customer"})

        assert response.status_code == 204, response.data
        assert ASKED == [("None", "customer", "customer"), ("ran", None, None)]
        live = response.renderer_context["request"]
        assert name_of(live.user) == name_of(live._request.user) == "agent"

    @pytest.mark.parametrize("stage", ["has_permission", "has_object_permission"])
    def test_a_class_that_authenticates_another_person_never_admits_the_caller(
        self, row: Author, stage: str
    ) -> None:
        """No hook: reading ``auth`` puts the header's staff over the user the view set."""

        def staff_behind_auth(self: Any, request: Any, view: Any, *target: Any) -> bool:
            _ = request.auth
            return bool(request.user.is_staff)

        class _Sets(ServiceUpdateView):
            authentication_classes = [ByHeader]
            permission_classes = []
            queryset = Author.objects.all()
            spec = _change(type("_Reads", (BasePermission,), {stage: staff_behind_auth}))

            def perform_authentication(self, request: Any) -> None:
                request.user = User.objects.get(username="customer")

        response = call(_Sets.as_view(), "put", {}, {"X-User": "agent"}, pk=row.pk)

        assert response.status_code == 403, response.data
        assert ("ran", None, None) not in ASKED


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

    def test_one_never_authenticated_is_not_authenticated_over_the_link(
        self, people: tuple[User, User]
    ) -> None:
        """A host set its user, so reading ``auth`` on a copy would put that user back."""
        staff, customer = people
        spec = ServiceSpec(service=_touched, permissions=(DRFPermissionCheck([_StaffBehindAuth]),))
        request = Request(
            factory.post("/", headers={"X-User": "agent"}), authenticators=[ByHeader()]
        )
        request.user = staff

        with pytest.raises(NotPermitted):
            dispatch(
                spec,
                principal=ActingFor((customer, staff)),
                arguments={},
                call_context={"request": request},
            )

        assert ASKED == []
        assert request.user == staff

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

    def test_a_copied_view_holds_the_copied_request(self, people: tuple[User, User]) -> None:
        """A class may keep a value on the request and read it back through the view."""
        kept: list[Any] = []

        class _Keeps(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                kept.extend((request, view))
                return True

        request, view = _carrying(people[0])
        DRFPermissionCheck([_Keeps]).has_permission(people[1], None, request=request, view=view)

        assert kept[0] is kept[1].request
        assert kept[0] is not request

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
    def has_permission(self, request: Any, view: Any) -> bool:
        ASKED.append((name_of(request.user), *sorted(request.data)))
        return True


def _titled(*, data: Any) -> None:
    ASKED.append(("ran", data["title"], data["file"].read()))


_READERS = {
    "data": lambda request: request.data,
    "FILES": lambda request: request.FILES,
    "Django's POST": lambda request: request._request.POST,
    "Django's FILES": lambda request: request._request.FILES,
}


class TestTheBodyIsReadOnce:
    """A class may read the body for another link before the live request has."""

    @staticmethod
    def _sent(fmt: str) -> dict[str, Any]:
        upload = {"file": SimpleUploadedFile("a.txt", b"bytes")} if fmt == "multipart" else {}
        return {"title": "t", **upload}

    def _ask(self, people: tuple[User, User], fmt: str, read: Any, *, plain: bool = False) -> Any:
        """The customer's answer from ``read``, on a request the agent sent, and that request."""
        found: list[Any] = []

        class _Reads(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                found.append(read(view.request if plain else request))
                return True

        sent = factory.post("/", self._sent(fmt), format=fmt)
        sent.user = people[0]
        request = sent if plain else Request(sent, parsers=[JSONParser(), MultiPartParser()])
        request.user = people[0]
        view = SimpleNamespace(request=request, kwargs={})
        carried = Request(factory.get("/")) if plain else request
        DRFPermissionCheck([_Reads]).has_permission(people[1], None, request=carried, view=view)
        return found[0], request

    @pytest.mark.parametrize(
        ("name", "fmt", "keys"),
        [
            ("data", "json", ["title"]),
            ("data", "multipart", ["file", "title"]),
            ("FILES", "multipart", ["file"]),
            ("Django's POST", "multipart", ["title"]),
            ("Django's FILES", "multipart", ["file"]),
        ],
    )
    def test_the_copy_reads_it_and_the_live_request_still_does(
        self, people: tuple[User, User], name: str, fmt: str, keys: list[str]
    ) -> None:
        found, live = self._ask(people, fmt, _READERS[name])

        assert sorted(found) == keys
        assert live.data["title"] == "t"
        assert fmt == "json" or live.data["file"].read() == b"bytes"

    def test_a_view_s_django_request_too(self, people: tuple[User, User]) -> None:
        found, live = self._ask(people, "multipart", lambda request: request.POST, plain=True)

        assert found["title"] == live.POST["title"] == "t"
        assert live.FILES["file"].read() == b"bytes"

    def test_a_raw_read_never_drains_the_live_stream(self, people: tuple[User, User]) -> None:
        def raw(request: Any) -> Any:
            with pytest.raises(RawPostDataException):
                return request.body

        _, live = self._ask(people, "json", raw)

        assert live.data == {"title": "t"}

    def test_a_write_through_a_mounted_view_keeps_its_upload(self) -> None:
        """A discriminated action asks its variants' checks before anything has read the body."""
        spec = ServiceSpec(
            service=_titled,
            permissions=(DRFPermissionCheck([_ReadsTheBody]),),
            validator=SerializerValidator(_Titled),
        )

        class _Uploads(AsHeader, ServiceViewSet):
            action_specs = {
                "create": DiscriminatedAction(specs={"only": spec}, discriminator=lambda: "only")
            }

        request = factory.post("/", self._sent("multipart"), format="multipart", headers=CHAIN)

        response = _Uploads.as_view({"post": "create"})(request)

        assert response.status_code == 204, response.data
        assert ASKED[:2] == [("agent", "file", "title"), ("customer", "file", "title")]
        assert ASKED[-1] == ("ran", "t", b"bytes")
