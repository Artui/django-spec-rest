from __future__ import annotations

from typing import Any, TypedDict

import pytest
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    SOURCE_CASES,
    ContextArguments,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    SourceCase,
    Unrestricted,
)
from rest_framework import serializers
from rest_framework.test import APIRequestFactory

from django_spec_rest import (
    SelectorListView,
    ServiceCreateView,
    ServiceUpdateView,
)
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from tests.testapp.models import Author
from tests.testapp.serializers import AuthorSerializer

pytestmark = pytest.mark.django_db

_factory = APIRequestFactory()
_OPEN = (Unrestricted(),)
_SEEN: dict[str, Any] = {}
_SERVER_OWNER = 99


class _Owner(TypedDict):
    owner: int


def _owner() -> _Owner:
    return {"owner": _SERVER_OWNER}


_READS = Parameters.of(
    Parameter("club", "integer", required=True),
    Parameter("note", "string"),
    Parameter("owner", "integer"),
)


def _listed(*, club: int, owner: int, note: str = "-") -> list[Any]:
    _SEEN.update(club=club, owner=owner, note=note)
    return []


def _created(*, club: int, owner: int, note: str = "-") -> None:
    _SEEN.update(club=club, owner=owner, note=note)


_LIST = SelectorListView.as_view(
    spec=SelectorSpec(
        kind=SelectorKind.LIST, selector=_listed, reads=_READS, kwargs=_owner, permissions=_OPEN
    ),
    serializer_class=AuthorSerializer,
)
_CREATE = ServiceCreateView.as_view(
    spec=ServiceSpec(
        service=_created, reads=_READS, kwargs=_owner, permissions=_OPEN, allow_none=True
    )
)


def _flat(sent: dict[str, Any]) -> dict[str, str]:
    return {name: str(value) for name, value in sent.items()}


def _call(channel: str, case: SourceCase) -> Any:
    _SEEN.clear()
    if channel == "query":
        return _LIST(_factory.get("/", _flat(case.sent)), **case.route)
    if channel == "json":
        return _CREATE(_factory.post("/", case.sent, format="json"), **case.route)
    return _CREATE(_factory.post("/", _flat(case.sent), format="multipart"), **case.route)


@pytest.mark.parametrize("channel", ["query", "json", "multipart"])
@pytest.mark.parametrize("case", SOURCE_CASES, ids=lambda case: f"{case.rule}-{case.name}")
def test_every_mount_answers_the_kernel_s_source_cases(channel: str, case: SourceCase) -> None:
    response = _call(channel, case)

    if case.conflict:
        assert response.status_code == 400, response.data
        assert sorted(response.data) == sorted(case.conflict)
        assert {detail.code for name in case.conflict for detail in response.data[name]} == {
            "conflict"
        }
        assert _SEEN == {}
    else:
        assert response.status_code in (200, 204), response.data
        assert {"note": "-", **case.arguments, "owner": _SERVER_OWNER} == _SEEN


class _Titled(serializers.Serializer):
    title = serializers.CharField(required=False)


def _club(*, club: int) -> Author | None:
    return Author.objects.filter(pk=club).first()


def _renamed(*, instance: Author, data: Any) -> None:
    _SEEN.update(instance=instance, data=dict(data))


_UPDATE = ServiceUpdateView.as_view(
    spec=ServiceSpec(
        service=_renamed,
        validator=SerializerValidator(_Titled),
        permissions=_OPEN,
        allow_none=True,
        instance_selector_spec=SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=_club,
            reads=Parameters.of(Parameter("club", "integer", required=True)),
        ),
    )
)


class TestAWritesTargetIsTheRoutes:
    @pytest.fixture
    def club(self) -> Author:
        _SEEN.clear()
        return Author.objects.create(name="a")

    @pytest.mark.parametrize("fmt", ["json", "multipart"])
    def test_a_body_contradicting_the_route_is_refused(self, club: Author, fmt: str) -> None:
        response = _UPDATE(
            _factory.put("/", {"club": club.pk + 1, "title": "t"}, format=fmt), club=club.pk
        )

        assert response.status_code == 400, response.data
        assert response.data["club"][0].code == "conflict"
        assert _SEEN == {}

    def test_a_query_contradicting_the_route_is_refused(self, club: Author) -> None:
        response = _UPDATE(
            _factory.put(f"/?club={club.pk + 1}", {"title": "t"}, format="json"), club=club.pk
        )

        assert response.status_code == 400, response.data
        assert response.data["club"][0].code == "conflict"

    @pytest.mark.parametrize("sent", ["body", "query"])
    def test_a_repeat_of_the_route_is_admitted(self, club: Author, sent: str) -> None:
        path = f"/?club={club.pk}" if sent == "query" else "/"
        body = {"title": "t", **({"club": str(club.pk)} if sent == "body" else {})}

        response = _UPDATE(_factory.put(path, body, format="json"), club=club.pk)

        assert response.status_code == 204, response.data
        assert {"instance": club, "data": {"title": "t"}} == _SEEN


def _built(*, arguments: Any) -> dict[str, Any]:
    _SEEN.update(arguments)
    return {}


def test_a_capture_of_a_name_a_view_hook_fills_is_refused() -> None:
    """P3: ``get_service_kwargs`` fills ``club``, so a route capturing it is refused."""

    class _Hooked(ServiceCreateView):
        spec = ServiceSpec(service=_created, reads=_READS, permissions=_OPEN, allow_none=True)

        def get_service_kwargs(self) -> dict[str, Any]:
            return {"club": 5, "owner": 1}

    with pytest.raises(ImproperlyConfigured, match=r"The route captures \['club'\]"):
        _Hooked.as_view()(_factory.post("/", {}, format="json"), club=3)


def test_a_context_argument_named_like_a_name_a_view_hook_fills_is_refused() -> None:
    """P6: the hook would replace the caller's scope on every call."""

    class _Hooked(ServiceCreateView):
        spec = ServiceSpec(
            service=_created,
            reads=_READS,
            permissions=_OPEN,
            allow_none=True,
            context_arguments=ContextArguments(
                parameters=Parameters.of(Parameter("tenant", "integer", required=True)),
                build=_built,
            ),
        )

        def get_service_kwargs(self) -> dict[str, Any]:
            return {"tenant": 1}

    with pytest.raises(ImproperlyConfigured, match=r"The context arguments \['tenant'\]"):
        _Hooked.as_view()(_factory.post("/", {"club": 3, "tenant": 2}, format="json"))


def test_a_context_argument_the_route_fills_answers_a_contradiction() -> None:
    """P6: a context argument filled by a capture is compared with the query as a read is."""
    view = SelectorListView.as_view(
        spec=SelectorSpec(
            kind=SelectorKind.LIST,
            selector=lambda: [],
            permissions=_OPEN,
            context_arguments=ContextArguments(
                parameters=Parameters.of(Parameter("club", "integer", required=True)),
                build=_built,
            ),
        ),
        serializer_class=AuthorSerializer,
    )
    _SEEN.clear()

    refused = view(_factory.get("/", {"club": "4"}), club=3)
    admitted = view(_factory.get("/", {"club": "3"}), club=3)

    assert refused.status_code == 400, refused.data
    assert refused.data["club"][0].code == "conflict"
    assert admitted.status_code == 200, admitted.data
    assert _SEEN == {"club": 3}


def _serializer_with(name: str, field: Any) -> type[serializers.Serializer]:
    return type("_Fields", (serializers.Serializer,), {name: field, "title": _title()})


def _title() -> serializers.CharField:
    return serializers.CharField(required=False)


def _kept(*, data: Any) -> None:
    _SEEN.update(data=dict(data))


def _create_view(serializer: type[serializers.Serializer]) -> Any:
    spec = ServiceSpec(
        service=_kept,
        validator=SerializerValidator(serializer),
        permissions=_OPEN,
        allow_none=True,
    )
    return ServiceCreateView.as_view(spec=spec)


@pytest.mark.parametrize("name", ["user", "result", "data"])
def test_a_field_named_like_a_dispatcher_seed_is_refused(name: str) -> None:
    """P2: the kernel refuses the parameter, which the Validator no longer hides from it."""
    with pytest.raises(ImproperlyConfigured, match=rf"\['{name}'\], which dispatch seeds itself"):
        _create_view(_serializer_with(name, serializers.CharField()))


@pytest.mark.parametrize("name", ["serializer", "action", "transport"])
def test_a_field_named_like_a_name_the_mount_reads_is_refused(name: str) -> None:
    """P2: the bound serializer and the call context's names are this mount's own."""
    view = _create_view(_serializer_with(name, serializers.CharField(required=False)))

    with pytest.raises(ImproperlyConfigured, match=rf"\['{name}'\], which this mount reads"):
        view(_factory.post("/", {"title": "t"}, format="json"))


def test_a_hidden_field_named_user_is_no_caller_s_name() -> None:
    """P2 names what a caller sends: DRF's ``CurrentUserDefault`` idiom is untouched."""
    hidden = serializers.HiddenField(default=serializers.CurrentUserDefault())
    view = _create_view(_serializer_with("user", hidden))
    _SEEN.clear()

    response = view(_factory.post("/", {"title": "t", "user": "someone"}, format="json"))

    assert response.status_code == 204, response.data
    assert _SEEN["data"]["title"] == "t"


@pytest.mark.parametrize("fmt", ["json", "multipart"])
def test_a_capture_named_like_a_field_leaves_the_body_s_value(fmt: str) -> None:
    """P4 exempts a namesake: the field is the caller's, on a form body as on JSON."""
    view = _create_view(_serializer_with("tenant", serializers.IntegerField()))
    _SEEN.clear()

    response = view(_factory.post("/", {"title": "t", "tenant": 999}, format=fmt), tenant="7")

    assert response.status_code == 204, response.data
    assert _SEEN["data"] == {"title": "t", "tenant": 999}


@pytest.mark.parametrize("name", ["request", "view"])
def test_a_field_named_request_or_view_is_still_the_caller_s(name: str) -> None:
    """Kernel 0.48.0 lets such a field take the seat; this pin fails when the kernel refuses it."""
    view = _create_view(_serializer_with(name, serializers.CharField()))
    _SEEN.clear()

    response = view(_factory.post("/", {"title": "t", name: "sent"}, format="json"))

    assert response.status_code == 204, response.data
    assert _SEEN["data"] == {"title": "t", name: "sent"}
