from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import User
from django_service_specs import (
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
)
from rest_framework.permissions import BasePermission
from rest_framework.renderers import BrowsableAPIRenderer
from rest_framework.response import Response
from rest_framework.serializers import CharField, Serializer
from rest_framework.throttling import BaseThrottle

from django_spec_rest import (
    DiscriminatedAction,
    SelectorListView,
    SelectorRetrieveView,
    ServiceCreateView,
    ServiceDeleteView,
    ServiceUpdateView,
    ServiceViewSet,
    selector_action,
    service_action,
)
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from tests.impersonation import ALLOWED, ASKED, REFUSED, UNSET_POLICY, AsHeader, call, name_of
from tests.impersonation import people as _people
from tests.testapp.models import Author
from tests.testapp.serializers import AuthorSerializer

pytestmark = pytest.mark.django_db

SEEN: list[tuple[str, str | None]] = []
"""Where a user was read, and whose name was there."""


@pytest.fixture(autouse=True)
def people() -> tuple[User, User]:
    SEEN.clear()
    ASKED.clear()
    return _people()


@pytest.fixture
def row() -> Author:
    return Author.objects.create(name="row")


class _Class(BasePermission):
    """The view's own class: the customer alone, by the request and by the view's request."""

    def has_permission(self, request: Any, view: Any) -> bool:
        SEEN.append(("permission_classes", name_of(request.user)))
        return name_of(request.user) == name_of(view.request.user) == "customer"

    def has_object_permission(self, request: Any, view: Any, obj: Any) -> bool:
        SEEN.append(("object permission", name_of(request.user)))
        return name_of(request.user) == "customer"


class _Throttle(BaseThrottle):
    def allow_request(self, request: Any, view: Any) -> bool:
        SEEN.append(("throttle", name_of(request.user)))
        return True


class _IsCustomer(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        SEEN.append(("spec check", name_of(principal)))
        return name_of(principal) == "customer"


_CHECKS = (_IsCustomer(), DRFPermissionCheck([_Class]))
_PK = Parameters.of(Parameter("pk", "integer", required=True))


def _ran(user: Any, impersonator: Any, request: Any) -> None:
    SEEN.append(("ran for", name_of(user)))
    SEEN.append(("ran by", name_of(impersonator)))
    SEEN.append(("request.user", name_of(request.user)))


def _listed(*, user: Any, impersonator: Any, request: Any) -> Any:
    _ran(user, impersonator, request)
    return Author.objects.order_by("pk")


def _found(*, pk: int, user: Any, impersonator: Any, request: Any) -> Author:
    _ran(user, impersonator, request)
    return Author.objects.get(pk=pk)


def _wrote(*, user: Any, impersonator: Any, request: Any, instance: Any = None) -> Any:
    _ran(user, impersonator, request)
    return instance or Author(pk=1, name="new")


class _Name(AuthorSerializer):
    """Its context's reader: who the presenter and the Validator render and check for."""

    def to_representation(self, instance: Any) -> dict[str, Any]:
        SEEN.append(("presented for", name_of(self.context["request"].user)))
        return {"name": instance.name}


_OUT = SerializerPresenter(_Name)
_TARGET = SelectorSpec(
    kind=SelectorKind.RETRIEVE, selector=lambda *, pk: Author.objects.get(pk=pk), reads=_PK
)
_LIST = SelectorSpec(kind=SelectorKind.LIST, selector=_listed, permissions=_CHECKS, presenter=_OUT)
_RETRIEVE = SelectorSpec(
    kind=SelectorKind.RETRIEVE, selector=_found, reads=_PK, permissions=_CHECKS, presenter=_OUT
)
_CREATE = ServiceSpec(
    service=_wrote,
    permissions=_CHECKS,
    validator=SerializerValidator(AuthorSerializer),
    presenter=_OUT,
)
_CHANGE = _CREATE.derive(instance_selector_spec=_TARGET)
_DELETE = ServiceSpec(
    service=_wrote, permissions=_CHECKS, instance_selector_spec=_TARGET, presenter=_OUT
)


class _Guarded(AsHeader):
    permission_classes = [_Class]
    throttle_classes = [_Throttle]


class _List(_Guarded, SelectorListView):
    spec = _LIST


class _Retrieve(_Guarded, SelectorRetrieveView):
    spec = _RETRIEVE


class _Create(_Guarded, ServiceCreateView):
    spec = _CREATE


class _Update(_Guarded, ServiceUpdateView):
    spec = _CHANGE


class _Delete(_Guarded, ServiceDeleteView):
    spec = _DELETE


def _by_user(*, user: Any) -> str:
    SEEN.append(("discriminator", name_of(user)))
    return "only"


class _Authors(_Guarded, ServiceViewSet):
    action_specs = {
        "list": _LIST,
        "retrieve": _RETRIEVE,
        "create": _CREATE,
        "update": _CHANGE,
        "destroy": _DELETE,
    }

    @service_action(_CHANGE, detail=True, methods=["post"])
    def rename(self) -> None: ...

    @service_action(DiscriminatedAction(specs={"only": _CREATE}, discriminator=_by_user))
    def chosen(self) -> None: ...

    @selector_action(_LIST)
    def recent(self) -> None: ...


_BODY = {"name": "sent"}


def _calls(views: Any, authors: Any) -> dict[str, Any]:
    """Every mount kind: the view, its method, body, whether it names a row, and its status."""
    listed, retrieve, create, update, delete = views
    return {
        "list view": (listed.as_view(), "get", None, False, 200),
        "retrieve view": (retrieve.as_view(), "get", None, True, 200),
        "create view": (create.as_view(), "post", _BODY, False, 201),
        "update view": (update.as_view(), "put", _BODY, True, 200),
        "patch view": (update.as_view(), "patch", _BODY, True, 200),
        "delete view": (delete.as_view(), "delete", None, True, 200),
        "list": (authors.as_view({"get": "list"}), "get", None, False, 200),
        "retrieve": (authors.as_view({"get": "retrieve"}), "get", None, True, 200),
        "create": (authors.as_view({"post": "create"}), "post", _BODY, False, 201),
        "update": (authors.as_view({"put": "update"}), "put", _BODY, True, 200),
        "partial_update": (
            authors.as_view({"patch": "partial_update"}),
            "patch",
            _BODY,
            True,
            200,
        ),
        "destroy": (authors.as_view({"delete": "destroy"}), "delete", None, True, 200),
        "service_action": (authors.as_view({"post": "rename"}), "post", _BODY, True, 200),
        "discriminated": (authors.as_view({"post": "chosen"}), "post", _BODY, False, 200),
        "selector_action": (authors.as_view({"get": "recent"}), "get", None, False, 200),
    }


_VIEWS = (_List, _Retrieve, _Create, _Update, _Delete)
_CALLS = _calls(_VIEWS, _Authors)


def _private(spec: Any) -> Any:
    return spec.derive(allow_impersonation=False)


class _PrivateAuthors(_Authors):
    action_specs = {name: _private(spec) for name, spec in _Authors.action_specs.items()}

    @service_action(_private(_CHANGE), detail=True, methods=["post"])
    def rename(self) -> None: ...

    @service_action(
        DiscriminatedAction(
            specs={"only": _private(_CREATE), "other": _private(_CREATE)}, discriminator=_by_user
        )
    )
    def chosen(self) -> None: ...

    @selector_action(_private(_LIST))
    def recent(self) -> None: ...


_PRIVATE_CALLS = _calls(
    [type(view.__name__, (view,), {"spec": _private(view.spec)}) for view in _VIEWS],
    _PrivateAuthors,
)


def _answers(mount: Any, row: Author) -> Any:
    view, method, data, detail, status = mount
    kwargs = {"pk": row.pk} if detail else {}
    return lambda headers=None: (call(view, method, data, headers, **kwargs), status)


@pytest.fixture(params=_CALLS)
def mounted(request: Any, row: Author) -> Any:
    return _answers(_CALLS[request.param], row)


@pytest.fixture(params=_PRIVATE_CALLS)
def private(request: Any, row: Author) -> Any:
    """The same mounts, each spec declaring ``allow_impersonation=False``."""
    return _answers(_PRIVATE_CALLS[request.param], row)


@ALLOWED
def test_the_call_is_judged_and_answered_as_the_subject(mounted: Any) -> None:
    response, status = mounted()

    assert response.status_code == status, response.data
    seen = dict(SEEN)
    assert seen.pop("ran by") == "agent"
    assert {"permission_classes", "throttle", "spec check", "ran for"} <= seen.keys()
    assert {name for name in seen.values() if name is not None} == {"customer"}
    assert None not in seen.values()


@ALLOWED
def test_the_subject_is_the_user_of_django_s_request_afterwards(mounted: Any) -> None:
    response, _ = mounted()

    assert name_of(response.request_seen.user) == "customer"
    assert response.request_seen.auth == "token-agent"


@pytest.mark.parametrize("policy", [UNSET_POLICY, REFUSED], ids=["no policy", "a refusing one"])
def test_nothing_runs_as_a_subject_the_policy_refuses(mounted: Any, policy: Any) -> None:
    with policy:
        response, _ = mounted()

    assert response.status_code == 403, response.data
    assert SEEN == []
    assert name_of(response.request_seen.user) == "agent"


@ALLOWED
def test_the_same_view_with_nobody_impersonated_is_the_signed_in_user_s(mounted: Any) -> None:
    response, status = mounted({"X-User": "customer"})

    assert response.status_code == status, response.data
    assert dict(SEEN)["ran by"] is None
    assert ASKED == []


@pytest.mark.parametrize("inactive", ["agent", "customer"])
@ALLOWED
def test_a_deactivated_person_on_either_side_is_refused(mounted: Any, inactive: str) -> None:
    User.objects.filter(username=inactive).update(is_active=False)

    response, _ = mounted()

    assert response.status_code == 403, response.data
    assert SEEN == []


@ALLOWED
def test_a_chain_leaves_the_request_s_user_and_runs_as_every_link(row: Author) -> None:
    """The view's classes ask whom DRF authenticated; the spec's callables see the chain."""

    class _Open(_List):
        permission_classes = []
        spec = _LIST.derive(permissions=(_Either(),))

    response = call(_Open.as_view(), headers={"X-User": "agent", "X-For": "customer"})

    assert response.status_code == 200, response.data
    assert [seen for seen in SEEN if seen[0] != "presented for"] == [
        ("throttle", "agent"),
        ("link", "agent"),
        ("link", "customer"),
        ("ran for", "agent>customer"),
        ("ran by", None),
        ("request.user", "agent"),
    ]


class _Either(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        SEEN.append(("link", name_of(principal)))
        return True


@pytest.mark.parametrize("inactive", ["agent", "customer"])
def test_a_deactivated_link_of_a_chain_is_refused(inactive: str) -> None:
    User.objects.filter(username=inactive).update(is_active=False)

    response = call(_Create.as_view(), "post", _BODY, {"X-User": "agent", "X-For": "customer"})

    assert response.status_code == 403, response.data
    assert SEEN == []


@ALLOWED
def test_a_chain_s_discriminator_and_serializer_read_the_whole_chain() -> None:
    held: list[Any] = []

    def context(*, user: Any, impersonator: Any) -> dict[str, Any]:
        held.append((name_of(user), name_of(impersonator)))
        return {}

    spec = _CREATE.derive(
        permissions=(_Either(),),
        validator=SerializerValidator(AuthorSerializer, serializer_context=context),
    )

    class _Chosen(AsHeader, ServiceViewSet):
        action_specs = {"create": DiscriminatedAction(specs={"only": spec}, discriminator=_by_user)}

    view = _Chosen.as_view({"post": "create"})
    call(view, "post", _BODY, {"X-User": "agent", "X-For": "customer"})
    call(view, "post", _BODY)

    assert [name for where, name in SEEN if where == "discriminator"] == [
        "agent>customer",
        "customer",
    ]
    assert set(held) == {("agent>customer", None), ("customer", "agent")}


@ALLOWED
def test_a_server_s_value_reaches_the_body_of_an_impersonated_write() -> None:
    """The edge matches its body by the principal the kernel hands the Validator: the subject."""
    kept: list[Any] = []

    def keep(*, data: Any) -> Author:
        kept.append(dict(data))
        return Author(pk=1, name=data["name"])

    class _Filled(AsHeader, ServiceCreateView):
        spec = _CREATE.derive(service=keep)

        def get_input_data(self, request: Any) -> dict[str, Any]:
            return {"name": f"by {name_of(request.user)}"}

    response = call(_Filled.as_view(), "post", {})

    assert response.status_code == 201, response.data
    assert kept == [{"name": "by customer"}]


class TestASpecThatRefusesImpersonation:
    @ALLOWED
    def test_nothing_of_it_runs_as_the_subject(self, private: Any) -> None:
        response, _ = private()

        assert response.status_code == 403, response.data
        assert SEEN == []
        assert ASKED == [("agent", "customer")]

    @ALLOWED
    def test_the_customer_runs_it_themselves(self, private: Any) -> None:
        response, status = private({"X-User": "customer"})

        assert response.status_code == status, response.data

    @pytest.mark.parametrize(("chosen", "status"), [("open", 201), ("private", 403)])
    @ALLOWED
    def test_one_variant_of_an_action_may_refuse_alone(self, chosen: str, status: int) -> None:
        class _Mixed(_Guarded, ServiceViewSet):
            action_specs = {
                "create": DiscriminatedAction(
                    specs={"open": _CREATE, "private": _private(_CREATE)},
                    discriminator=lambda: chosen,
                )
            }

        response = call(_Mixed.as_view({"post": "create"}), "post", _BODY)

        assert response.status_code == status, response.data
        assert (("ran for", "customer") in SEEN) is (chosen == "open")

    @ALLOWED
    def test_a_handler_of_the_view_s_own_is_judged_as_the_subject(self) -> None:
        class _Own(_PrivateAuthors):
            def mine(self, request: Any) -> Response:
                return Response(name_of(request.user))

        response = call(_Own.as_view({"get": "mine"}))

        assert (response.status_code, response.data) == (200, "customer")


_FULL = {"get": "list", "post": "create"}


class TestOptions:
    @pytest.mark.parametrize("view", [_Create.as_view(), _Authors.as_view(_FULL)])
    @ALLOWED
    def test_it_describes_what_the_subject_may_send(self, view: Any) -> None:
        response = call(view, "options")

        assert response.status_code == 200
        assert "POST" in response.data["actions"]
        assert ("spec check", "customer") in SEEN
        assert ("spec check", "agent") not in SEEN

    @pytest.mark.parametrize(
        "view", [_PRIVATE_CALLS["create view"][0], _PrivateAuthors.as_view(_FULL)]
    )
    @ALLOWED
    def test_a_spec_that_refuses_impersonation_is_left_out(self, view: Any) -> None:
        response = call(view, "options")
        own = call(view, "options", headers={"X-User": "customer"})

        assert (response.status_code, own.status_code) == (200, 200)
        assert "POST" not in response.data.get("actions", {})
        assert "POST" in own.data["actions"]

    @ALLOWED
    def test_only_the_variants_that_allow_it_are_described(self) -> None:
        class _Mixed(_Guarded, ServiceViewSet):
            action_specs = {
                "create": DiscriminatedAction(
                    specs={"open": _CREATE, "private": _private(_REASONED)},
                    discriminator=lambda: "open",
                )
            }

        view = _Mixed.as_view({"post": "create"})
        impersonated = call(view, "options").data["actions"]["POST"]["anyOf"]
        own = call(view, "options", headers={"X-User": "customer"}).data["actions"]["POST"]

        assert [list(variant["properties"]) for variant in impersonated] == [["name"]]
        assert [list(variant["properties"]) for variant in own["anyOf"]] == [["name"], ["reason"]]

    @pytest.mark.parametrize("policy", [UNSET_POLICY, REFUSED], ids=["no policy", "a refusing one"])
    @pytest.mark.parametrize("view", [_Create.as_view(), _Authors.as_view(_FULL)])
    def test_a_subject_the_policy_refuses_is_told_nothing(self, view: Any, policy: Any) -> None:
        with policy:
            response = call(view, "options")

        assert response.status_code == 403
        assert SEEN == []


class _Reason(Serializer):
    reason = CharField()


_REASONED = _CREATE.derive(validator=SerializerValidator(_Reason))


class TestTheBrowsablePage:
    @pytest.mark.parametrize("viewset", [_Authors, _PrivateAuthors])
    @ALLOWED
    def test_a_form_is_offered_only_where_the_spec_allows_it(self, viewset: Any) -> None:
        class _Page(viewset):
            action_specs = {**viewset.action_specs, "list": _LIST}
            renderer_classes = [BrowsableAPIRenderer]

        view = _Page.as_view(_FULL)
        impersonated, own = call(view), call(view, headers={"X-User": "customer"})

        assert (impersonated.status_code, own.status_code) == (200, 200)
        assert b'method="POST"' in own.content
        assert (b'method="POST"' in impersonated.content) is (viewset is _Authors)
