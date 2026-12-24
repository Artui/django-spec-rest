from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpRequest
from rest_framework.authentication import BaseAuthentication
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import BasePermission
from rest_framework.request import Request

from django_spec_rest.service_specs.build_offline_context import build_offline_context
from django_spec_rest.service_specs.copy_request import copy_request
from django_spec_rest.service_specs.drf_not_authenticated import DRFNotAuthenticated
from django_spec_rest.service_specs.drf_not_permitted import DRFNotPermitted
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.put_user import put_user
from tests.impersonation import factory
from tests.stand_in import standing_in

STAFF, CUSTOMER, OTHER = User(pk=1), User(pk=2), User(pk=3)


def _django() -> Any:
    request: Any = HttpRequest()
    request.method, request.user, request.session = "GET", STAFF, {}
    return request


def _posted(fmt: str = "multipart", *, drf: bool) -> Any:
    upload = {"file": SimpleUploadedFile("a.txt", b"bytes")} if fmt == "multipart" else {}
    sent: Any = factory.post("/", {"title": "t", **upload}, format=fmt)
    sent.user = STAFF
    if not drf:
        return sent
    request = Request(sent, parsers=[JSONParser(), MultiPartParser()])
    request.user = STAFF
    return request


def _asked(principal: Any, request: Any, read: Any, *, view: Any = None) -> Any:
    """What a permission class reads when ``principal`` is asked about over ``request``."""
    found: list[Any] = []

    class _Reads(BasePermission):
        def has_permission(self, request: Any, view: Any) -> bool:
            found.append(read(request, view))
            return True

    view = view or SimpleNamespace(kwargs={})
    DRFPermissionCheck([_Reads]).has_permission(principal, None, request=request, view=view)
    return found[0]


class TestTheCallersRequestIsLeftAlone:
    def test_an_offline_context_built_over_it(self) -> None:
        live = _django()
        before = dict(vars(live))

        context = build_offline_context(
            CUSTOMER, http_request=standing_in(live, CUSTOMER), query_params={"a": "1"}
        )

        assert vars(live) == before
        assert context.request.user is context.request._request.user is CUSTOMER
        assert context.request._request.method == "POST"
        assert context.request.query_params["a"] == "1"

    def test_a_permission_check_asked_over_it(self) -> None:
        live = _django()
        before = dict(vars(live))

        found = _asked(CUSTOMER, standing_in(live, CUSTOMER), lambda request, view: request.user)

        assert vars(live) == before
        assert found is CUSTOMER

    def test_a_permission_check_asked_over_a_drf_one(self) -> None:
        live = _posted(drf=True)
        before, django_before = dict(vars(live)), dict(vars(live._request))

        _asked(OTHER, standing_in(live, CUSTOMER), lambda request, view: request.user)

        assert vars(live) == before
        assert vars(live._request) == django_before

    def test_the_copy_keeps_what_the_server_gave_the_request(self) -> None:
        live = _posted(drf=False)
        live.resolver_match = match = object()

        copied = build_offline_context(CUSTOMER, http_request=standing_in(live, CUSTOMER)).request

        assert copied.resolver_match is match
        assert copied.build_absolute_uri("/x/") == "http://testserver/x/"
        assert copied._request.POST["title"] == "t"


class TestTheCopyAnswersWithThePrincipal:
    """A stand-in reads its own ``user`` first, so a write to its target alone changes nothing."""

    def test_over_a_drf_request(self) -> None:
        def read(request: Any, view: Any) -> Any:
            return request.user, async_to_sync(request.auser)(), request._request.user

        request = standing_in(_posted(drf=True), CUSTOMER)

        assert _asked(OTHER, request, read) == (OTHER, OTHER, OTHER)
        assert request.user is CUSTOMER

    def test_over_a_django_request(self) -> None:
        def read(request: Any, view: Any) -> Any:
            django = request._request
            return request.user, django.user, async_to_sync(django.auser)()

        request = standing_in(_django(), CUSTOMER)

        assert _asked(OTHER, request, read) == (OTHER, OTHER, OTHER)
        assert async_to_sync(request.auser)() is CUSTOMER

    def test_a_name_the_stand_in_does_not_answer_itself_goes_to_its_target(self) -> None:
        request = copy_request(standing_in(_django(), CUSTOMER))
        del vars(request)["auser"]

        put_user(request, OTHER)

        assert "auser" not in vars(request)
        assert async_to_sync(request.auser)() is request.user is OTHER

    def test_a_request_with_no_dict_of_its_own_takes_the_write(self) -> None:
        class _Slotted:
            __slots__ = ("auser", "user")

        request: Any = _Slotted()

        put_user(request, OTHER)

        assert async_to_sync(request.auser)() is request.user is OTHER


class TestTheBodyIsReadThroughIt:
    @pytest.mark.parametrize(
        ("fmt", "read", "keys"),
        [
            ("json", lambda request, view: request.data, ["title"]),
            ("multipart", lambda request, view: request.data, ["file", "title"]),
            ("multipart", lambda request, view: request.FILES, ["file"]),
            ("multipart", lambda request, view: request._request.POST, ["title"]),
        ],
    )
    def test_over_a_drf_request(self, fmt: str, read: Any, keys: list[str]) -> None:
        live = _posted(fmt, drf=True)

        assert sorted(_asked(OTHER, standing_in(live, CUSTOMER), read)) == keys
        assert live.data["title"] == "t"
        assert fmt == "json" or live.data["file"].read() == b"bytes"

    def test_over_the_django_request_a_view_holds(self) -> None:
        live = _posted(drf=False)
        view = SimpleNamespace(kwargs={}, request=standing_in(live, CUSTOMER))

        def read(request: Any, view: Any) -> Any:
            return view.request.POST["title"], view.request.FILES["file"].name

        assert _asked(OTHER, Request(_django()), read, view=view) == ("t", "a.txt")
        assert live.FILES["file"].read() == b"bytes"


class _Staff(BaseAuthentication):
    def authenticate(self, request: Any) -> Any:
        return STAFF, "token"

    def authenticate_header(self, request: Any) -> str:
        return "Token"


class _Refuses(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        return False


class TestWhoAuthenticatedIt:
    def _live(self) -> Any:
        return Request(_django(), authenticators=[_Staff()])

    def test_an_authenticated_one_keeps_its_token_and_its_authenticator(self) -> None:
        live = self._live()
        assert live.auth == "token"

        def read(request: Any, view: Any) -> Any:
            return request.auth, type(request.successful_authenticator)

        assert _asked(OTHER, standing_in(live, CUSTOMER), read) == ("token", _Staff)

    def test_one_never_authenticated_is_not_authenticated_over_the_principal(self) -> None:
        live = self._live()

        def read(request: Any, view: Any) -> Any:
            return request.auth, request.successful_authenticator, request._request.user

        assert _asked(OTHER, standing_in(live, CUSTOMER), read) == (None, None, OTHER)
        assert "_auth" not in vars(live)

    def test_a_refusal_of_an_authenticated_one_is_not_a_request_to_sign_in(self) -> None:
        live = self._live()
        assert live.auth == "token"

        with pytest.raises(DRFNotPermitted) as refused:
            DRFPermissionCheck([_Refuses]).has_permission(
                OTHER, None, request=standing_in(live, CUSTOMER), view=SimpleNamespace(kwargs={})
            )

        assert not isinstance(refused.value, DRFNotAuthenticated)


@pytest.mark.parametrize("request_", [_django(), Request(_django())], ids=["django", "drf"])
def test_a_request_with_no_hook_is_copied_attribute_by_attribute(request_: Any) -> None:
    clone = copy_request(request_)

    assert type(clone) is type(request_)
    assert clone is not request_
    assert vars(clone) is not vars(request_)
    assert vars(clone) == vars(request_)
    assert all(vars(clone)[name] is value for name, value in vars(request_).items())
