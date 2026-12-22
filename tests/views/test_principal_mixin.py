from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.mixins import UserPassesTestMixin
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import Http404
from django.test import override_settings
from django.urls import path
from django_service_specs import (
    Impersonating,
    NotPermitted,
    PrincipalUnavailable,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
    dispatch,
)
from django_service_specs.types.unset import UNSET
from rest_framework.exceptions import AuthenticationFailed, NotAuthenticated
from rest_framework.permissions import BasePermission, IsAdminUser
from rest_framework.renderers import BrowsableAPIRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.schemas.generators import BaseSchemaGenerator
from rest_framework.settings import api_settings
from rest_framework.viewsets import GenericViewSet

from django_spec_rest import (
    ActionSerializerResolver,
    DiscriminatedAction,
    SelectorListView,
    ServiceCreateView,
    ServiceViewSet,
    selector_action,
    service_action,
)
from django_spec_rest.selectors.utils import dispatch_kernel_selector, dispatch_selector_for_spec
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.views.mutation.utils import (
    dispatch_discriminated_action,
    dispatch_mutation_for_spec,
)
from tests.impersonation import (
    ALLOWED,
    ASKED,
    REFUSED,
    UNSET_POLICY,
    AsHeader,
    ByHeader,
    call,
    factory,
    name_of,
    people,
)
from tests.testapp.serializers import AuthorSerializer

pytestmark = pytest.mark.django_db

SEEN: list[Any] = []


@pytest.fixture(autouse=True)
def _people() -> None:
    SEEN.clear()
    ASKED.clear()
    people()


def _who(*, user: Any, impersonator: Any) -> list[Any]:
    SEEN.append((name_of(user), name_of(impersonator)))
    return []


_SPEC = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=_who,
    permissions=(Unrestricted(),),
    presenter=SerializerPresenter(AuthorSerializer),
)
_WRITE = ServiceSpec(service=_who, permissions=(Unrestricted(),))
_AS_CUSTOMER = {"X-User": "agent", "X-As": "customer"}


class _List(AsHeader, SelectorListView):
    spec = _SPEC


def _impersonate(request: Any) -> Any:
    return Impersonating(actor=request.user, subject=User.objects.get(username="customer"))


class TestWhoEarlyCodeSees:
    @ALLOWED
    def test_initial_check_permissions_and_get_queryset_read_the_subject(self) -> None:
        class _Early(_List):
            def initial(self, request: Any, *args: Any, **kwargs: Any) -> None:
                SEEN.append(("initial", name_of(request.user)))
                super().initial(request, *args, **kwargs)

            def check_permissions(self, request: Any) -> None:
                SEEN.append(("check_permissions", name_of(request.user)))
                super().check_permissions(request)

            def get_queryset(self) -> Any:
                SEEN.append(("get_queryset", name_of(self.request.user)))
                return super().get_queryset()

            def list(self, request: Any, *args: Any, **kwargs: Any) -> Any:
                self.get_queryset()
                return super().list(request, *args, **kwargs)

        assert call(_Early.as_view()).status_code == 200
        assert SEEN == [
            ("initial", "customer"),
            ("check_permissions", "customer"),
            ("get_queryset", "customer"),
            ("customer", "agent"),
        ]

    @ALLOWED
    def test_code_ahead_of_drf_s_request_reads_whom_django_authenticated(self) -> None:
        read: list[Any] = []

        class _Early(UserPassesTestMixin, _List):
            def setup(self, request: Any, *args: Any, **kwargs: Any) -> None:
                super().setup(request, *args, **kwargs)
                read.append(name_of(request.user))

            def test_func(self) -> bool:
                read.append(name_of(self.request.user))
                return True

            def initial(self, request: Any, *args: Any, **kwargs: Any) -> None:
                super().initial(request, *args, **kwargs)
                read.append((name_of(request.user), request.auth))

        request = factory.get("/", headers=_AS_CUSTOMER)
        request.user = User.objects.get(username="agent")

        assert _Early.as_view()(request).status_code == 200
        assert read == ["agent", "agent", ("customer", "token-agent")]

    @UNSET_POLICY
    def test_early_code_that_swallows_the_refusal_still_never_sees_the_subject(self) -> None:
        class _Swallows(_List):
            def initial(self, request: Any, *args: Any, **kwargs: Any) -> None:
                try:
                    SEEN.append(name_of(request.user))
                except NotPermitted:
                    SEEN.append(name_of(request.user))
                super().initial(request, *args, **kwargs)

        assert call(_Swallows.as_view()).status_code == 403
        assert SEEN == ["agent"]

    @ALLOWED
    def test_a_view_that_authenticates_lazily_is_asked_before_its_classes(self) -> None:
        class _Lazy(_List):
            def perform_authentication(self, request: Any) -> None: ...

        assert call(_Lazy.as_view()).status_code == 200
        assert SEEN == [("customer", "agent")]

    @ALLOWED
    def test_a_user_the_view_put_there_first_is_whom_the_hook_reads(self) -> None:
        class _Records(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                SEEN.append(name_of(request.user))
                return True

        class _Put(_List):
            permission_classes = [_Records]

            def initialize_request(self, request: Any, *args: Any, **kwargs: Any) -> Any:
                made = super().initialize_request(request, *args, **kwargs)
                made.user = User.objects.get(username="agent")
                return made

        assert call(_Put.as_view(), headers={"X-As": "customer"}).status_code == 200
        assert SEEN == ["customer", ("customer", "agent")]

    @ALLOWED
    def test_request_auser_answers_the_subject(self) -> None:
        class _Async(_List):
            def list(self, request: Any, *args: Any, **kwargs: Any) -> Response:
                return Response(name_of(async_to_sync(request.auser)()))

        assert call(_Async.as_view()).data == "customer"


class TestTheHook:
    @ALLOWED
    def test_it_is_asked_once_a_request(self) -> None:
        asked: list[Any] = []

        class _Counts(_List):
            renderer_classes = [BrowsableAPIRenderer]

            def get_principal(self, request: Any) -> Any:
                asked.append(name_of(request.user))
                return super().get_principal(request)

        view = _Counts.as_view()
        assert call(view).status_code == 200
        assert asked == ["agent"]
        assert call(view, "options").status_code == 200
        assert asked == ["agent", "agent"]

    @ALLOWED
    @pytest.mark.parametrize("viewset", [False, True], ids=["view", "viewset"])
    def test_as_view_takes_it_as_a_function_of_the_request(self, viewset: bool) -> None:
        if viewset:
            view = ServiceViewSet.as_view(
                {"get": "list"},
                action_specs={"list": _SPEC},
                get_principal=_impersonate,
                authentication_classes=[ByHeader],
            )
        else:
            view = SelectorListView.as_view(
                spec=_SPEC, get_principal=_impersonate, authentication_classes=[ByHeader]
            )

        assert call(view).status_code == 200
        assert SEEN == [("customer", "agent")]

    @pytest.mark.parametrize("base", [SelectorListView, ServiceCreateView, ServiceViewSet])
    def test_an_async_one_is_refused_when_the_view_is_built(self, base: Any) -> None:
        async def hook(self: Any, request: Any) -> Any: ...

        actions = ({"get": "list"},) if base is ServiceViewSet else ()
        with pytest.raises(ImproperlyConfigured, match="_Async.get_principal must be a sync"):
            type("_Async", (base,), {"get_principal": hook}).as_view(*actions)
        with pytest.raises(ImproperlyConfigured, match="get_principal must be a sync"):
            base.as_view(*actions, get_principal=hook)

    def test_one_that_cannot_be_called_is_refused_when_the_view_is_built(self) -> None:
        with pytest.raises(ImproperlyConfigured, match="get_principal must be a sync callable"):
            SelectorListView.as_view(spec=_SPEC, get_principal=None)

    def test_none_names_nobody(self) -> None:
        view = _List.as_view(get_principal=lambda request: None)

        with pytest.raises(ImproperlyConfigured, match="is None, which names nobody"):
            call(view)
        assert SEEN == []

    def test_none_is_the_answer_where_drf_authenticates_nobody_as_none(self) -> None:
        with override_settings(
            REST_FRAMEWORK={
                **api_settings.user_settings,
                "UNAUTHENTICATED_USER": None,
            }
        ):
            assert call(_List.as_view(), headers={"X-None": "1"}).status_code == 200
        assert SEEN == [(None, None)]

    def test_one_reading_its_own_answer_is_refused(self) -> None:
        class _Loops(_List):
            def get_principal(self, request: Any) -> Any:
                return self.handed_principal(request)

        with pytest.raises(ImproperlyConfigured, match="asked for its own answer"):
            call(_Loops.as_view())

    def test_its_own_default_is_the_request_s_user(self) -> None:
        class _Falls(_List):
            def get_principal(self, request: Any) -> Any:
                return SelectorListView.get_principal(self, request)

        assert call(_Falls.as_view()).status_code == 200
        assert SEEN == [("agent", None)]

    def test_a_user_it_answers_runs_the_call_and_leaves_the_request_s(self) -> None:
        view = _List.as_view(get_principal=lambda request: User.objects.get(username="customer"))

        response = call(view)

        assert SEEN == [("customer", None)]
        assert name_of(response.request_seen.user) == "agent"


class TestAViewWithNoHook:
    """It is served as before the hook existed, whoever ``request.user`` is."""

    @pytest.mark.parametrize(("hooked", "status"), [(False, 200), (True, 403)])
    def test_a_handler_of_its_own_still_answers_a_deactivated_user(
        self, hooked: bool, status: int
    ) -> None:
        class _Host(*((AsHeader,) if hooked else ()), ServiceViewSet):
            authentication_classes = [ByHeader]

            def mine(self, request: Any) -> Response:
                return Response(name_of(request.user))

        User.objects.filter(username="agent").update(is_active=False)

        assert (
            call(_Host.as_view({"get": "mine"}), headers={"X-User": "agent"}).status_code == status
        )


class TestARefusal:
    @pytest.mark.parametrize(
        ("refusal", "status"),
        [
            (NotPermitted("Not you."), 403),
            (PrincipalUnavailable("Gone."), 403),
            (PermissionDenied(), 403),
            (Http404(), 404),
            (NotAuthenticated(), 401),
        ],
        ids=lambda value: type(value).__name__,
    )
    @pytest.mark.parametrize("browsable", [False, True], ids=["json", "browsable"])
    def test_the_hook_s_own_is_a_drf_response(
        self, refusal: Exception, status: int, browsable: bool
    ) -> None:
        def hook(request: Any) -> Any:
            raise refusal

        class _Refuses(ServiceViewSet):
            authentication_classes = [ByHeader]
            action_specs = {"list": _SPEC, "create": _WRITE}

        renderers = [BrowsableAPIRenderer] if browsable else api_settings.DEFAULT_RENDERER_CLASSES
        view = _Refuses.as_view(
            {"get": "list", "post": "create"}, get_principal=hook, renderer_classes=renderers
        )

        response = call(view)

        assert response.status_code == status
        assert SEEN == []
        assert b'method="POST"' not in response.content

    def test_a_failed_authentication_never_asks_the_hook(self) -> None:
        class _Fails(ByHeader):
            def authenticate(self, request: Any) -> Any:
                raise AuthenticationFailed()

        def hook(request: Any) -> Any:  # pragma: no cover - never asked
            SEEN.append("asked")
            return request.user

        view = SelectorListView.as_view(
            spec=_SPEC,
            get_principal=hook,
            authentication_classes=[_Fails],
            renderer_classes=[BrowsableAPIRenderer],
        )

        assert call(view).status_code == 401
        assert SEEN == []

    @pytest.mark.parametrize(
        ("headers", "status"), [({}, 401), (_AS_CUSTOMER, 403)], ids=["anonymous", "subject"]
    )
    @ALLOWED
    def test_who_is_asked_to_sign_in_is_decided_by_who_authenticated(
        self, headers: Any, status: int
    ) -> None:
        response = call(_List.as_view(permission_classes=[IsAdminUser]), headers=headers)

        assert response.status_code == status


class TestAPolicyRefusal:
    """Answered as DRF's ``permission_denied``: whom nobody authenticated is asked to sign in."""

    @pytest.mark.parametrize("policy", [ALLOWED, REFUSED, UNSET_POLICY], ids=["no", "off", "unset"])
    def test_an_anonymous_caller_is_asked_to_sign_in(self, policy: Any) -> None:
        with policy:
            response = call(_List.as_view(), headers={"X-As": "customer"})

        assert response.status_code == 401
        assert response["WWW-Authenticate"] == "Token"
        live = response.renderer_context["request"]
        assert name_of(live.user) is None and name_of(live._request.user) is None
        assert SEEN == []

    @REFUSED
    def test_an_actor_who_signed_in_is_refused(self) -> None:
        response = call(_List.as_view())

        assert response.status_code == 403
        assert not response.has_header("WWW-Authenticate")
        live = response.renderer_context["request"]
        assert name_of(live.user) == name_of(live._request.user) == "agent"
        assert SEEN == []

    @REFUSED
    def test_a_view_with_no_authenticators_has_nobody_to_ask(self) -> None:
        view = _List.as_view(authentication_classes=[])

        assert call(view, headers={"X-As": "customer"}).status_code == 403
        assert SEEN == []

    @REFUSED
    def test_a_user_the_view_set_by_hand_stays_and_the_hook_is_asked_once(self) -> None:
        asked: list[Any] = []

        class _Sets(_List):
            def perform_authentication(self, request: Any) -> None:
                request.user = User.objects.get(username="agent")

            def get_principal(self, request: Any) -> Any:
                asked.append(name_of(request.user))
                return _impersonate(request)

        response = call(_Sets.as_view(), headers={})

        assert response.status_code == 403
        assert asked == ["agent"]
        assert name_of(response.renderer_context["request"].user) == "agent"

    def test_the_hook_s_own_refusal_of_an_anonymous_caller_is_as_raised(self) -> None:
        def hook(request: Any) -> Any:
            raise NotPermitted("Not you.")

        response = call(_List.as_view(get_principal=hook), headers={})

        assert response.status_code == 403
        assert response.data["detail"] == "Not you."


def _late_hook(request: Any) -> Any:
    return request.user


class TestAHookListedAfterTheView:
    """It would be ignored, and the call run as whom DRF authenticated, so it is refused."""

    @pytest.mark.parametrize(
        ("bases", "actions"),
        [
            ((SelectorListView, AsHeader), ()),
            ((ServiceViewSet, AsHeader), ({"get": "list"},)),
            ((ActionSerializerResolver, GenericViewSet, AsHeader), ({"get": "list"},)),
        ],
        ids=["generic view", "viewset", "DRF's viewset and a mixin"],
    )
    def test_as_view_refuses_it(self, bases: tuple[type, ...], actions: tuple[Any, ...]) -> None:
        late = type("_Late", bases, {})

        with pytest.raises(ImproperlyConfigured, match="_Late.*List AsHeader before"):
            late.as_view(*actions)

    @ALLOWED
    def test_one_handed_to_as_view_wins(self) -> None:
        late = type("_Late", (SelectorListView, AsHeader), {"spec": _SPEC})

        view = late.as_view(get_principal=_late_hook, authentication_classes=[ByHeader])

        assert call(view).status_code == 200
        assert SEEN == [("agent", None)]

    @ALLOWED
    def test_one_listed_first_hides_a_later_one(self) -> None:
        class _Later:
            def get_principal(self, request: Any) -> Any:  # pragma: no cover - never asked
                return None

        both = type("_Both", (AsHeader, SelectorListView, _Later), {"spec": _SPEC})

        assert call(both.as_view()).status_code == 200
        assert SEEN == [("customer", "agent")]

    def test_a_view_with_no_other_hook_is_left_alone(self) -> None:
        class _Unrelated:
            greeting = "hello"

        plain = type("_Plain", (SelectorListView, _Unrelated), {"spec": _SPEC})

        assert call(plain.as_view(authentication_classes=[ByHeader])).status_code == 200
        assert SEEN == [("agent", None)]


class TestHandedPrincipal:
    def test_it_is_the_request_s_user_with_no_hook(self) -> None:
        class _Second(SelectorListView):
            authentication_classes = [ByHeader]
            spec = _SPEC

            def list(self, request: Any, *args: Any, **kwargs: Any) -> Response:
                assert self.handed_principal(request) is request.user
                return Response()

        assert call(_Second.as_view()).status_code == 200

    @ALLOWED
    def test_a_second_call_runs_as_the_first_did(self) -> None:
        class _Second(_List):
            def list(self, request: Any, *args: Any, **kwargs: Any) -> Response:
                dispatch(_SPEC, principal=self.handed_principal(request), arguments={})
                return super().list(request, *args, **kwargs)

        assert call(_Second.as_view()).status_code == 200
        assert SEEN == [("customer", "agent"), ("customer", "agent")]

    @ALLOWED
    def test_a_view_of_one_s_own_hands_a_principal_to_the_dispatch_function(self) -> None:
        class _Own(SelectorListView):
            authentication_classes = [ByHeader]

            def list(self, request: Any, *args: Any, **kwargs: Any) -> Response:
                dispatch_selector_for_spec(self, _SPEC, principal=_impersonate(request))
                return Response(name_of(request.user))

        assert call(_Own.as_view()).data == "customer"
        assert SEEN == [("customer", "agent")]


class TestAnExplicitPrincipal:
    """A view of one's own hands ``principal=`` to the function that serves its spec."""

    _SERVING = ["_mutation", "_discriminated", "_selector", "_kernel_selector"]

    @staticmethod
    def _serve(serving: Any, principal: Any = _impersonate, method: str = "post") -> Any:
        class _Own(SelectorListView):
            authentication_classes = [ByHeader]
            spec = _SPEC

            def _served(self, request: Any, *args: Any, **kwargs: Any) -> Response:
                serving(self, request, principal(request))
                return Response(name_of(request.user))

            get = post = _served

        return call(_Own.as_view(), method, {} if method == "post" else None)

    @staticmethod
    def _mutation(view: Any, request: Any, principal: Any) -> None:
        dispatch_mutation_for_spec(
            view,
            request,
            _WRITE,
            instance=UNSET,
            default_status=201,
            render_instance_on_none=False,
            principal=principal,
        )

    @staticmethod
    def _discriminated(view: Any, request: Any, principal: Any) -> None:
        def chosen(*, user: Any) -> str:
            SEEN.append(("chosen by", name_of(user)))
            return "only"

        dispatch_discriminated_action(
            view,
            request,
            DiscriminatedAction(specs={"only": _WRITE}, discriminator=chosen),
            default_status=201,
            render_instance_on_none=False,
            principal=principal,
        )

    @staticmethod
    def _selector(view: Any, request: Any, principal: Any) -> None:
        dispatch_selector_for_spec(view, _SPEC, principal=principal)

    @staticmethod
    def _kernel_selector(view: Any, request: Any, principal: Any) -> None:
        dispatch_kernel_selector(view, _SPEC, principal=principal)

    @pytest.mark.parametrize("name", _SERVING)
    @ALLOWED
    def test_it_is_whom_the_call_runs_as(self, name: str) -> None:
        response = self._serve(getattr(self, name))

        assert response.data == "customer"
        assert SEEN[-1] == ("customer", "agent")
        assert name != "_discriminated" or SEEN[0] == ("chosen by", "customer")

    @pytest.mark.parametrize("name", _SERVING)
    def test_none_is_not_the_request_s_user(self, name: str) -> None:
        with pytest.raises(ImproperlyConfigured, match="is None, which names nobody"):
            self._serve(getattr(self, name), lambda request: None)
        assert SEEN == []

    @pytest.mark.parametrize("name", _SERVING)
    @UNSET_POLICY
    def test_the_policy_is_asked_of_it(self, name: str) -> None:
        assert self._serve(getattr(self, name)).status_code == 403
        assert SEEN == []


class TestAViewTheHookIsNeverSeatedOn:
    """Its permission classes were asked about another person, so its first call is refused."""

    @staticmethod
    def _actions() -> dict[str, Any]:
        def read(self: Any) -> None: ...
        def write(self: Any) -> None: ...

        return {
            "authentication_classes": [ByHeader],
            "read": selector_action(_SPEC)(read),
            "write": service_action(_WRITE)(write),
        }

    @pytest.mark.parametrize(("method", "action"), [("get", "read"), ("post", "write")])
    def test_drf_s_own_viewset_with_a_hook(self, method: str, action: str) -> None:
        bare = type("_Bare", (AsHeader, GenericViewSet), self._actions())

        with pytest.raises(ImproperlyConfigured, match="_Bare defines get_principal"):
            call(bare.as_view({method: action}), method)
        assert SEEN == []

    def test_a_mixin_listed_behind_drf_s_view(self) -> None:
        behind = type(
            "_Behind", (AsHeader, GenericViewSet, ActionSerializerResolver), self._actions()
        )

        with pytest.raises(ImproperlyConfigured, match="_Behind.get_principal.. was not asked"):
            call(behind.as_view({"get": "read"}))
        assert SEEN == []

    @ALLOWED
    def test_the_mixin_listed_first_seats_it(self) -> None:
        first = type(
            "_First", (AsHeader, ActionSerializerResolver, GenericViewSet), self._actions()
        )

        assert call(first.as_view({"get": "read"})).status_code == 200
        assert SEEN == [("customer", "agent")]

    def test_a_viewset_with_a_method_of_that_name_and_no_spec_is_left_alone(self) -> None:
        """A host's own method keeps its own signature where nothing of this package's runs."""

        class _Host(GenericViewSet):
            authentication_classes = [ByHeader]

            def get_principal(self) -> str:
                return "investigator"

            def mine(self, request: Any) -> Response:
                return Response(self.get_principal())

        assert call(_Host.as_view({"get": "mine"})).data == "investigator"

    def test_drf_s_own_viewset_with_no_hook_runs_as_ever(self) -> None:
        bare = type("_Bare", (GenericViewSet,), self._actions())

        assert call(bare.as_view({"get": "read"})).status_code == 200
        assert SEEN == [("agent", None)]


def test_the_schema_of_a_view_with_a_hook_is_the_one_without() -> None:
    generators = pytest.importorskip("drf_spectacular.generators")

    def document(base: Any) -> Any:
        view = type("_Listed", (base,), {"spec": _SPEC, "__doc__": "Rows."})
        patterns = [path("a/", view.as_view())]
        generator = generators.SchemaGenerator(patterns=patterns)
        return generator.get_schema(request=Request(factory.get("/"), authenticators=[ByHeader()]))

    class _Plain(SelectorListView):
        authentication_classes = [ByHeader]

    assert document(_List)["paths"] == document(_Plain)["paths"]
    assert SEEN == [(None, None), (None, None)]


def test_drf_s_schema_generator_asks_the_classes_about_the_reader() -> None:
    """It judges a view it never dispatched, so the hook was never asked and has no answer."""

    class _Staff(_List):
        permission_classes = [IsAdminUser]

    request = Request(factory.get("/"))
    generator = BaseSchemaGenerator()
    allowed = []
    for name in ("agent", "customer"):
        request.user = User.objects.get(username=name)
        view = generator.create_view(_Staff.as_view(), "GET", request)
        allowed.append(generator.has_view_permissions("/", "GET", view))

    assert allowed == [True, False]
