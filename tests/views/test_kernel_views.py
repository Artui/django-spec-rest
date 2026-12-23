from __future__ import annotations

import dataclasses
from typing import Any, TypedDict, cast

import django_filters
import pytest
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.db.models import QuerySet
from django_filters.rest_framework import DjangoFilterBackend
from django_service_specs import (
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    UnknownArguments,
    Unrestricted,
    UnsetType,
)
from django_service_specs.types.unset import UNSET
from rest_framework import serializers
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework.views import APIView

from django_spec_rest import SelectorListView, SelectorRetrieveView, ServiceCreateView
from django_spec_rest.dispatch import dispatch_kernel_spec as edge_module
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from django_spec_rest.views.mutation.utils import dispatch_mutation_for_spec
from tests.testapp.models import Author, Post
from tests.testapp.serializers import AuthorSerializer, PostSerializer

pytestmark = pytest.mark.django_db

factory = APIRequestFactory()
_OPEN = (Unrestricted(),)


class _AuthorInput(serializers.Serializer):
    name = serializers.CharField(max_length=20)


def _create_author(*, data: dict[str, Any]) -> Author:
    return Author.objects.create(name=data["name"])


_CREATE = ServiceSpec(
    service=_create_author,
    permissions=_OPEN,
    validator=SerializerValidator(_AuthorInput),
    presenter=SerializerPresenter(AuthorSerializer),
)


class _CreateView(ServiceCreateView):
    """A create view over a kernel spec."""

    spec = _CREATE


def _view(spec: ServiceSpec, base: type[_CreateView] = _CreateView) -> Any:
    return type("_View", (base,), {"spec": spec}).as_view()


def _post(view: Any, body: Any, *, format: str = "json", **kwargs: Any) -> Response:
    return view(factory.post("/", body, format=format), **kwargs)


class TestACreateView:
    def test_creates_and_presents_through_the_spec_s_presenter(self) -> None:
        response = _post(_view(_CREATE), {"name": "Ada"})
        assert response.status_code == 201
        assert response.data == {"id": Author.objects.get().pk, "name": "Ada"}

    def test_the_view_s_own_classes_refuse_before_the_spec_runs(self) -> None:
        """A kernel spec's checks are its ``permissions``, asked by ``dispatch``."""

        class _Deny(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                return False

        view = type("_View", (_CreateView,), {"permission_classes": [_Deny]}).as_view()
        assert _post(view, {"name": "Ada"}).status_code == 403
        assert not Author.objects.exists()

    def test_a_kernel_spec_passes_as_view(self) -> None:
        """A kernel spec well declared passes the checks ``as_view()`` runs."""
        assert callable(_CreateView.as_view())

    def test_a_kernel_selector_spec_on_a_mutation_view_is_refused_at_as_view(self) -> None:
        with pytest.raises(ImproperlyConfigured, match="is a SelectorSpec"):
            type("_View", (_CreateView,), {"spec": _ONE}).as_view()

    def test_the_serializer_s_refusal_is_drf_s_400(self) -> None:
        response = _post(_view(_CREATE), {"name": "x" * 21})
        assert response.status_code == 400
        assert response.data["name"][0].code == "max_length"
        assert not Author.objects.exists()

    def test_nothing_to_present_answers_204(self) -> None:
        spec = ServiceSpec(
            service=lambda: None, permissions=_OPEN, presenter=SerializerPresenter(AuthorSerializer)
        )
        response = _post(_view(spec), {})
        assert response.status_code == 204
        assert response.data is None

    def test_a_body_under_a_204_default_answers_200(self) -> None:
        """A ``204`` carries no body, so a value to present goes out under ``200``."""

        class _Destroy(APIView):
            def post(self, request: Any) -> Response:
                return dispatch_mutation_for_spec(
                    self,
                    request,
                    _CREATE,
                    instance=None,
                    default_status=204,
                    render_instance_on_none=False,
                )

        response = _post(_Destroy.as_view(), {"name": "Ada"})
        assert response.status_code == 200
        assert response.data["name"] == "Ada"

    def test_a_body_that_is_no_object_is_refused_as_a_whole(self) -> None:
        response = _post(_view(_CREATE), [{"name": "Ada"}])
        assert response.status_code == 400
        assert response.data == {"detail": "The body must be an object; got list."}


class TestTheCallsContext:
    def test_the_view_s_request_and_view_reach_the_service_and_its_serializer(self) -> None:
        seen: dict[str, Any] = {}

        class _Input(serializers.Serializer):
            name = serializers.CharField()

            def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
                seen["serializer"] = (self.context["request"], self.context["view"])
                return attrs

        def service(*, data: dict[str, Any], request: Any, view: Any, call_context: Any) -> None:
            seen["service"] = (request, view)
            seen["call_context"] = call_context

        spec = ServiceSpec(
            service=service, permissions=_OPEN, validator=SerializerValidator(_Input)
        )
        response = _post(_view(spec), {"name": "Ada"})
        assert response.status_code == 204
        request, view = seen["service"]
        assert isinstance(view, _CreateView)
        assert request is view.request
        assert seen["serializer"] == (request, view)
        # The request's one dict, the view's own, holding DRF's standard entries.
        assert seen["call_context"] is view._call_context
        assert seen["call_context"]["request"] is request
        assert seen["call_context"]["view"] is view


class TestAnUndeclaredKeyByDefault:
    """The edge dispatches under ``IGNORE``: a key no parameter declares is dropped, as
    DRF drops a key no serializer field declares, so a client sending a row back with
    its ``id`` is not refused, and neither is a body of nothing but such keys."""

    @pytest.mark.parametrize(
        ("body", "data"),
        [({"title": "t", "id": 1}, {"title": "t"}), ({"nope": 1}, {})],
        ids=["beside-a-field", "alone"],
    )
    def test_an_undeclared_body_key_is_dropped_by_default(
        self, body: dict[str, Any], data: dict[str, Any]
    ) -> None:
        received: list[dict[str, Any]] = []

        class _Input(serializers.Serializer):
            title = serializers.CharField(required=False)

        spec = ServiceSpec(
            service=lambda *, data: received.append(data),
            permissions=_OPEN,
            validator=SerializerValidator(_Input),
        )
        response = _post(_view(spec), body)
        assert response.status_code == 204, response.data
        assert received == [data]

    def test_an_undeclared_query_key_is_dropped_by_default(self) -> None:
        spec = SelectorSpec(
            kind=SelectorKind.LIST,
            selector=lambda: Post.objects.all(),
            permissions=_OPEN,
        )
        cls = type("_View", (SelectorListView,), {"spec": spec, "serializer_class": PostSerializer})
        response = cls.as_view()(factory.get("/?nope=1"))
        assert response.status_code == 200, response.data
        assert response.data == []


class TestNothingIsStripped:
    @pytest.mark.parametrize("key", ["request", "serializer"])
    def test_a_key_no_field_declares_is_an_unknown_argument_under_reject(
        self, key: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(edge_module, "UNKNOWN_ARGUMENTS", UnknownArguments.REJECT)
        response = _post(_view(_CREATE), {"name": "Ada", key: "x"})
        assert response.status_code == 400
        assert key in response.data
        assert "Unknown argument." in str(response.data[key])
        assert not Author.objects.exists()

    @pytest.mark.parametrize("key", ["request", "serializer"])
    def test_a_key_no_field_declares_is_dropped_under_ignore(
        self, key: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The kernel drops it, never the edge: the edge still strips nothing."""
        monkeypatch.setattr(edge_module, "UNKNOWN_ARGUMENTS", UnknownArguments.IGNORE)
        response = _post(_view(_CREATE), {"name": "Ada", key: "x"})
        assert response.status_code == 201, response.data
        assert response.data == {"id": Author.objects.get().pk, "name": "Ada"}


class _OwnerPk(serializers.Serializer):
    title = serializers.CharField(required=False)
    owner = serializers.IntegerField(required=False)


class _OwnsTitle(TypedDict):
    title: str


class _OwnsOwner(TypedDict):
    owner: int


class _MayFillOwner(TypedDict):
    owner: int | UnsetType


def _declines_title() -> _OwnsTitle:
    return cast(_OwnsTitle, {"title": UNSET})


def _declines_owned_owner() -> _OwnsOwner:
    return cast(_OwnsOwner, {"owner": UNSET})


def _declines_owner() -> _MayFillOwner:
    return {"owner": UNSET}


def _owner_pk(*, user: Any) -> dict[str, Any]:
    return {"owner": user.pk}


def _post_as(principal: User, spec: ServiceSpec, body: Any) -> tuple[Response, dict[str, Any]]:
    """Post ``body`` as ``principal`` to ``spec``'s create view, and what its service received."""
    received: dict[str, Any] = {}
    spec = dataclasses.replace(spec, service=lambda *, data: received.update(data))
    request = factory.post("/", body, format="json")
    force_authenticate(request, user=principal)
    return _view(spec)(request), received


class TestInputDataOverAField:
    """The kernel hands a Validator only the ``input_data`` keys its parameters declare."""

    def _spec(self, input_data: Any) -> ServiceSpec:
        return ServiceSpec(
            service=lambda: None,
            permissions=_OPEN,
            validator=SerializerValidator(_OwnerPk),
            input_data=input_data,
        )

    def test_the_provider_s_value_outranks_the_client_s(self) -> None:
        principal = User.objects.create(username="ada")
        other = User.objects.create(username="bo")
        calls: list[Any] = []

        def owner_pk(*, user: Any) -> dict[str, Any]:
            calls.append(user)
            return {"owner": user.pk}

        response, received = _post_as(
            principal, self._spec(owner_pk), {"title": "t", "owner": other.pk}
        )
        assert response.status_code == 204, response.data
        assert received == {"title": "t", "owner": principal.pk}
        assert calls == [principal]

    def test_the_provider_s_value_reaches_a_body_leaving_the_field_out(self) -> None:
        principal = User.objects.create(username="ada")
        response, received = _post_as(principal, self._spec(_owner_pk), {"title": "t"})
        assert response.status_code == 204, response.data
        assert received == {"title": "t", "owner": principal.pk}

    def test_the_view_s_spec_presents_what_its_twin_returned(self) -> None:
        """The edge dispatches the spec's recording twin."""
        principal = User.objects.create(username="ada")

        def create(*, data: dict[str, Any]) -> Author:
            return Author.objects.create(name=f"{data['title']}-{data['owner']}")

        spec = ServiceSpec(
            service=create,
            permissions=_OPEN,
            validator=SerializerValidator(_OwnerPk),
            input_data=_owner_pk,
            presenter=SerializerPresenter(AuthorSerializer),
        )
        request = factory.post("/", {"title": "t", "owner": 7}, format="json")
        force_authenticate(request, user=principal)
        response = _view(spec)(request)
        assert response.status_code == 201, response.data
        assert response.data == {"id": Author.objects.get().pk, "name": f"t-{principal.pk}"}

    def test_an_owned_field_it_declines_is_absent_not_the_client_s(self) -> None:
        principal = User.objects.create(username="ada")
        response, received = _post_as(
            principal, self._spec(_declines_owned_owner), {"title": "t", "owner": 7}
        )
        assert response.status_code == 204, response.data
        assert received == {"title": "t"}

    def test_a_declinable_field_it_declines_stays_the_client_s(self) -> None:
        principal = User.objects.create(username="ada")
        response, received = _post_as(
            principal, self._spec(_declines_owner), {"title": "t", "owner": 7}
        )
        assert response.status_code == 204, response.data
        assert received == {"title": "t", "owner": 7}

    @pytest.mark.parametrize("extra", [{}, {"owner": 7}], ids=["plain", "another-field"])
    def test_an_owned_parameter_it_declines_never_takes_the_client_s_value(
        self, extra: dict[str, Any]
    ) -> None:
        """Beside another field too."""
        principal = User.objects.create(username="ada")
        response, received = _post_as(
            principal, self._spec(_declines_title), {"title": "from the client", **extra}
        )
        assert response.status_code == 204, response.data
        assert received == extra

    def test_a_hook_s_value_for_an_owned_parameter_it_declines_is_never_bound(self) -> None:
        """The provider owns ``title``."""
        received: dict[str, Any] = {}
        spec = dataclasses.replace(
            self._spec(_declines_title), service=lambda *, data: received.update(data)
        )
        view = type(
            "_View",
            (_CreateView,),
            {"spec": spec, "get_input_data": lambda self, *_: {"title": "from the hook"}},
        ).as_view()
        request = factory.post("/", {"title": "from the client"}, format="json")
        force_authenticate(request, user=User.objects.create(username="ada"))

        response = view(request)

        assert response.status_code == 204, response.data
        assert received == {}


class TestTheArgumentsAreReadAsTheKernelReadsAWire:
    def test_a_form_body_is_read_as_its_serializer_reads_it(self) -> None:
        class _Input(serializers.Serializer):
            title = serializers.CharField()
            views = serializers.IntegerField(required=False)
            published = serializers.BooleanField(required=False)

        received: dict[str, Any] = {}
        spec = ServiceSpec(
            service=lambda *, data: received.update(data),
            permissions=_OPEN,
            validator=SerializerValidator(_Input),
        )
        response = _post(
            _view(spec),
            {"title": "t", "views": "3", "published": "", "csrfmiddlewaretoken": "x"},
            format="multipart",
        )
        assert response.status_code == 204, response.data
        # ``views`` parsed to the integer its field declares and a blank boolean absent.
        assert received == {"title": "t", "views": 3}

    def test_a_form_s_true_is_a_boolean(self) -> None:
        """A form's ``"true"`` is the serializer's to parse: the kernel's typed check."""

        class _Input(serializers.Serializer):
            published = serializers.BooleanField()

        received: dict[str, Any] = {}
        spec = ServiceSpec(
            service=lambda *, data: received.update(data),
            permissions=_OPEN,
            validator=SerializerValidator(_Input),
        )
        response = _post(_view(spec), {"published": "true"}, format="multipart")
        assert response.status_code == 204, response.data
        assert received == {"published": True}

    def test_a_json_body_is_not_read_as_flat_strings(self) -> None:
        """A JSON ``"true"`` is a string, typed by the client."""

        class _Input(serializers.Serializer):
            published = serializers.BooleanField()

        spec = ServiceSpec(
            service=lambda: None, permissions=_OPEN, validator=SerializerValidator(_Input)
        )
        response = _post(_view(spec), {"published": "true"})
        assert response.status_code == 400
        assert str(response.data["published"][0]) == "Expected a boolean."

    def test_a_declared_capture_is_coerced_and_an_undeclared_one_is_no_argument(self) -> None:
        received: dict[str, Any] = {}
        seen_kwargs: dict[str, Any] = {}

        class _SeesKwargs(BasePermission):
            def has_permission(self, request: Any, view: Any) -> bool:
                seen_kwargs.update(view.kwargs)
                return True

        def service(*, data: dict[str, Any], author: int) -> None:
            received.update(data, author=author)

        spec = ServiceSpec(
            service=service,
            permissions=_OPEN,
            reads=Parameters.of(Parameter("author", "integer")),
            validator=SerializerValidator(_AuthorInput),
        )
        view = type("_View", (_CreateView,), {"spec": spec, "permission_classes": [_SeesKwargs]})
        response = _post(view.as_view(), {"name": "Ada"}, author="4", tenant="acme")
        assert response.status_code == 204, response.data
        assert received == {"name": "Ada", "author": 4}
        assert seen_kwargs == {"author": "4", "tenant": "acme"}

    def test_a_body_contradicting_a_capture_is_refused(self) -> None:
        received: dict[str, Any] = {}
        spec = ServiceSpec(
            service=lambda *, author: received.update(author=author),
            permissions=_OPEN,
            reads=Parameters.of(Parameter("author", "integer", required=True)),
        )
        response = _post(_view(spec), {"author": 9}, author="4")
        assert response.status_code == 400, response.data
        assert list(response.data) == ["author"]
        assert received == {}

    def test_a_capture_on_a_json_body_is_coerced(self) -> None:
        received: dict[str, Any] = {}
        spec = ServiceSpec(
            service=lambda *, draft: received.update(draft=draft),
            permissions=_OPEN,
            reads=Parameters.of(Parameter("draft", "boolean", required=True)),
        )
        response = _post(_view(spec), {}, draft="true")
        assert response.status_code == 204, response.data
        assert received == {"draft": True}

    def test_a_form_body_contradicting_a_capture_is_refused(self) -> None:
        received: dict[str, Any] = {}
        spec = ServiceSpec(
            service=lambda *, author: received.update(author=author),
            permissions=_OPEN,
            reads=Parameters.of(Parameter("author", "integer", required=True)),
        )
        response = _post(_view(spec), {"author": "9"}, format="multipart", author="4")
        assert response.status_code == 400, response.data
        assert list(response.data) == ["author"]
        assert received == {}


class TestAManySpec:
    def test_a_list_body_is_its_rows_and_its_output_selector_s_re_read_is_presented(
        self,
    ) -> None:
        """The kernel runs a ``many`` spec's output selector on the service's result."""
        reread: dict[str, Any] = {}

        def create(*, data: list[dict[str, Any]]) -> list[Author]:
            return [Author.objects.create(name=row["name"]) for row in data]

        def again(*, result: list[Author]) -> QuerySet[Author]:
            reread["result"] = result
            return Author.objects.filter(pk__in=[a.pk for a in result]).order_by("-name")

        spec = ServiceSpec(
            service=create,
            permissions=_OPEN,
            many=True,
            validator=SerializerValidator(_AuthorInput),
            output_selector_spec=SelectorSpec(
                kind=SelectorKind.LIST,
                selector=again,
                presenter=SerializerPresenter(AuthorSerializer),
            ),
        )
        response = _post(_view(spec), [{"name": "Ada"}, {"name": "Bo"}])
        assert response.status_code == 201, response.data
        assert [row["name"] for row in response.data] == ["Bo", "Ada"]
        assert [a.name for a in reread["result"]] == ["Ada", "Bo"]

    def test_a_declared_capture_reaches_a_many_spec_beside_its_rows(self) -> None:
        received: dict[str, Any] = {}

        def create(*, data: list[dict[str, Any]], author: int) -> None:
            received.update(names=[row["name"] for row in data], author=author)

        spec = ServiceSpec(
            service=create,
            permissions=_OPEN,
            many=True,
            reads=Parameters.of(Parameter("author", "integer")),
            validator=SerializerValidator(_AuthorInput),
        )
        response = _post(_view(spec), [{"name": "Ada"}], author="4")
        assert response.status_code == 204, response.data
        assert received == {"names": ["Ada"], "author": 4}


class TestATargetTheViewHandsOver:
    def test_a_missing_row_the_spec_s_lookup_finds_is_404(self) -> None:
        spec = ServiceSpec(
            service=lambda *, instance: None,
            permissions=_OPEN,
            instance_selector_spec=SelectorSpec(
                kind=SelectorKind.RETRIEVE,
                selector=lambda *, pk: Author.objects.filter(pk=pk).first(),
                reads=Parameters.of(Parameter("pk", "integer", required=True)),
            ),
        )

        class _Update(APIView):
            def post(self, request: Any, **kwargs: Any) -> Response:
                return dispatch_mutation_for_spec(
                    self,
                    request,
                    spec,
                    instance=UNSET,
                    default_status=200,
                    render_instance_on_none=True,
                )

        assert _post(_Update.as_view(), {}, pk="1").status_code == 404


class _AuthorsByName(SelectorListView):
    serializer_class = AuthorSerializer


class _OneAuthor(SelectorRetrieveView):
    serializer_class = AuthorSerializer


def _get(view: type, spec: SelectorSpec, path: str = "/", **kwargs: Any) -> Response:
    cls = type("_View", (view,), {"spec": spec})
    return cls.as_view()(factory.get(path), **kwargs)


_ONE = SelectorSpec(
    kind=SelectorKind.RETRIEVE,
    selector=lambda *, pk: Author.objects.filter(pk=pk).first(),
    reads=Parameters.of(Parameter("pk", "integer", required=True)),
    permissions=_OPEN,
)


class TestARetrieveView:
    def test_the_route_s_capture_finds_the_row(self) -> None:
        author = Author.objects.create(name="Ada")
        response = _get(_OneAuthor, _ONE, pk=str(author.pk))
        assert response.status_code == 200
        assert response.data == {"id": author.pk, "name": "Ada"}

    def test_a_kernel_selector_spec_passes_as_view(self) -> None:
        assert callable(type("_View", (_OneAuthor,), {"spec": _ONE}).as_view())

    def test_a_kernel_service_spec_on_a_selector_view_is_refused_at_as_view(self) -> None:
        with pytest.raises(ImproperlyConfigured, match="is a ServiceSpec"):
            type("_View", (_OneAuthor,), {"spec": _CREATE}).as_view()

    def test_a_list_spec_on_a_retrieve_view_is_refused_at_as_view(self) -> None:
        spec = SelectorSpec(kind=SelectorKind.LIST, selector=Author.objects.all, permissions=_OPEN)
        with pytest.raises(ImproperlyConfigured, match="spec.kind is"):
            type("_View", (_OneAuthor,), {"spec": spec}).as_view()

    def test_the_selector_s_call_context_is_the_view_s_own(self) -> None:
        author = Author.objects.create(name="Ada")
        seen: dict[str, Any] = {}

        def one(*, pk: int, call_context: Any, view: Any) -> Author:
            seen.update(call_context=call_context, view=view)
            return Author.objects.get(pk=pk)

        spec = SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=one,
            reads=Parameters.of(Parameter("pk", "integer", required=True)),
            permissions=_OPEN,
        )
        assert _get(_OneAuthor, spec, pk=str(author.pk)).status_code == 200
        assert seen["call_context"] is seen["view"]._call_context

    def test_a_missing_row_is_404(self) -> None:
        assert _get(_OneAuthor, _ONE, pk="1").status_code == 404

    def test_a_kernel_retrieve_asks_the_view_s_object_permission(self) -> None:
        author = Author.objects.create(name="Ada")

        class _NotThisRow(BasePermission):
            def has_object_permission(self, request: Any, view: Any, obj: Any) -> bool:
                return obj.pk != author.pk

        cls = type("_View", (_OneAuthor,), {"spec": _ONE, "permission_classes": [_NotThisRow]})
        response = cls.as_view()(factory.get("/"), pk=str(author.pk))
        assert response.status_code == 403


class TestAListView:
    def test_the_query_string_is_read_by_the_declaration(self) -> None:
        Author.objects.create(name="Ada")
        kept = Author.objects.create(name="Bo")
        other = Author.objects.create(name="Cy")
        received: dict[str, Any] = {}

        def authors(*, ids: list[int], named: str = "") -> QuerySet[Author]:
            received.update(ids=ids, named=named)
            return Author.objects.filter(pk__in=ids).order_by("pk")

        spec = SelectorSpec(
            kind=SelectorKind.LIST,
            selector=authors,
            reads=Parameters.of(
                Parameter("ids", "array", items="integer", required=True),
                Parameter("named", "string", required=False),
            ),
            permissions=_OPEN,
        )
        response = _get(_AuthorsByName, spec, f"/?ids={kept.pk},{other.pk}&named=")
        assert response.status_code == 200, response.data
        assert [row["name"] for row in response.data] == ["Bo", "Cy"]
        # A comma list of integers is its elements, coerced.
        assert received == {"ids": [kept.pk, other.pk], "named": ""}

    def test_an_undeclared_query_key_is_an_unknown_argument_under_reject(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(edge_module, "UNKNOWN_ARGUMENTS", UnknownArguments.REJECT)
        spec = SelectorSpec(
            kind=SelectorKind.LIST,
            selector=lambda: Post.objects.all(),
            permissions=_OPEN,
        )
        cls = type("_View", (SelectorListView,), {"spec": spec, "serializer_class": PostSerializer})
        response = cls.as_view()(factory.get("/?nope=1"))
        assert response.status_code == 400
        assert "Unknown argument." in str(response.data["nope"])

    def test_a_query_string_s_true_is_a_boolean(self) -> None:
        received: dict[str, Any] = {}

        def authors(*, published: bool) -> QuerySet[Author]:
            received.update(published=published)
            return Author.objects.none()

        spec = SelectorSpec(
            kind=SelectorKind.LIST,
            selector=authors,
            reads=Parameters.of(Parameter("published", "boolean", required=True)),
            permissions=_OPEN,
        )
        response = _get(_AuthorsByName, spec, "/?published=true")
        assert response.status_code == 200, response.data
        assert received == {"published": True}

    def test_a_filter_set_beside_django_filter_s_backend_is_refused_at_as_view(self) -> None:
        """Both apply a ``FilterSet`` to the list, so the list would be filtered twice."""

        class _ByName(django_filters.FilterSet):
            class Meta:
                model = Author
                fields = ["name"]

        spec = SelectorSpec(
            kind=SelectorKind.LIST,
            selector=Author.objects.all,
            permissions=_OPEN,
            filter_set=_ByName,
        )
        assert callable(type("_View", (_AuthorsByName,), {"spec": spec}).as_view())
        backed = {"spec": spec, "filter_backends": [DjangoFilterBackend]}
        with pytest.raises(ImproperlyConfigured, match="filtered twice"):
            type("_View", (_AuthorsByName,), backed).as_view()
