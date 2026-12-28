from __future__ import annotations

import re
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.urls import path
from django_service_specs import (
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.openapi import AutoSchema
from drf_spectacular.settings import spectacular_settings
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.authentication import BasicAuthentication
from rest_framework.routers import SimpleRouter
from rest_framework.views import APIView

import django_spec_rest.openapi
from django_spec_rest import (
    DiscriminatedAction,
    SelectorListView,
    ServiceCreateView,
    ServiceViewSet,
)
from django_spec_rest.openapi import PermissionDeniedSerializer, enable_openapi
from django_spec_rest.openapi.reserved_components_hook import reserved_components_hook
from django_spec_rest.openapi.service_auto_schema import ServiceAutoSchema
from tests.openapi.conftest import ENABLED

pytestmark = pytest.mark.usefixtures("documented_setup")


@pytest.fixture(autouse=True)
def _no_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    """The project's own hooks only, so the package's is there because the call put it there."""
    monkeypatch.setattr(spectacular_settings, "POSTPROCESSING_HOOKS", [])


class _Signed(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        return principal is not None


def _write(*checks: PermissionCheck) -> ServiceSpec:
    return ServiceSpec(service=lambda: None, permissions=checks)


def _read(*checks: PermissionCheck) -> SelectorSpec:
    return SelectorSpec(kind=SelectorKind.LIST, selector=lambda: [], permissions=checks)


def _view(base: type, spec: Any, **attrs: Any) -> Any:
    attrs = {"authentication_classes": [BasicAuthentication], **attrs}
    return type("_View", (base,), {"spec": spec, **attrs}).as_view()


def _choosing_urls() -> list[Any]:
    action = DiscriminatedAction(
        discriminator=lambda data: data["kind"],
        specs={"a": _write(_Signed()), "b": _write(_Signed())},
    )
    viewset = type(
        "_Choosing",
        (ServiceViewSet,),
        {"authentication_classes": [BasicAuthentication], "action_specs": {"create": action}},
    )
    router = SimpleRouter()
    router.register("choosing", viewset, basename="choosing")
    return router.urls


def _document(*patterns: Any) -> dict[str, Any]:
    return SchemaGenerator(patterns=list(patterns)).get_schema(request=None, public=True)


def _statuses(document: dict[str, Any]) -> dict[str, set[str]]:
    return {
        f"{method} {route}": set(operation["responses"])
        for route, operations in document["paths"].items()
        for method, operation in operations.items()
    }


def _components(document: dict[str, Any]) -> set[str]:
    return set(document.get("components", {}).get("schemas", {}))


class _DocumentsEvery422(ServiceAutoSchema):
    def documents_service_error(self, spec: Any) -> bool:
        return True


class _NoCallerRefusals(ServiceAutoSchema):
    def documents_caller_refusals(self, spec: Any) -> bool:
        return False


class TestTheClassPassedIn:
    def test_is_the_schema_of_every_class_the_call_sets(self) -> None:
        enable_openapi(schema_class=_DocumentsEvery422)
        assert {type(vars(cls)["schema"]) for cls in ENABLED} == {_DocumentsEvery422}

    def test_documents_a_view_of_the_package_s(self) -> None:
        enable_openapi(schema_class=_DocumentsEvery422)
        route = path("v/", _view(ServiceCreateView, _write(Unrestricted())))
        assert "422" in _statuses(_document(route))["post /v/"]

    def test_leaves_the_reserved_names_refused_on_a_project_s_view(self) -> None:
        enable_openapi(schema_class=_DocumentsEvery422)
        assert [reserved_components_hook] == spectacular_settings.POSTPROCESSING_HOOKS

        class PermissionDenied(serializers.Serializer[Any]):
            code = serializers.CharField()

        @extend_schema(responses={200: PermissionDenied})
        class _Projects(APIView):
            schema = AutoSchema()

            def get(self, request: Any) -> Any: ...

        # Resolved first, the package's view leaves the project's for the hook alone to refuse.
        packages = path("a/", _view(ServiceCreateView, _write(_Signed())))
        with pytest.raises(ImproperlyConfigured, match="the component 'PermissionDenied'"):
            _document(packages, path("p/", _Projects.as_view()))

    def test_documents_the_reserved_components(self) -> None:
        enable_openapi(schema_class=_DocumentsEvery422)
        document = _document(path("v/", _view(ServiceCreateView, _write(_Signed()))))
        assert {"PermissionDenied", "NotAuthenticated"} <= _components(document)

    @pytest.mark.parametrize(
        ("again", "schema"),
        [({}, ServiceAutoSchema), ({"schema_class": _NoCallerRefusals}, _NoCallerRefusals)],
        ids=["with no class", "with another class"],
    )
    def test_gives_way_to_a_later_call(self, again: dict[str, Any], schema: type) -> None:
        enable_openapi(schema_class=_DocumentsEvery422)
        enable_openapi(**again)
        assert {type(vars(cls)["schema"]) for cls in ENABLED} == {schema}
        assert [reserved_components_hook] == spectacular_settings.POSTPROCESSING_HOOKS


@pytest.mark.parametrize(
    ("given", "named"),
    [
        (AutoSchema, "drf_spectacular.openapi.AutoSchema"),
        (ServiceAutoSchema(), "ServiceAutoSchema object"),
        ("api.schema.ApiSchema", "'api.schema.ApiSchema'"),
    ],
    ids=["drf-spectacular's own", "an instance", "a dotted path"],
)
def test_what_is_no_service_auto_schema_class_is_refused_with_nothing_set(
    given: Any, named: str
) -> None:
    with pytest.raises(ImproperlyConfigured, match=re.escape(named)):
        enable_openapi(schema_class=given)
    assert [cls for cls in ENABLED if "schema" in vars(cls)] == []
    assert spectacular_settings.POSTPROCESSING_HOOKS == []


class TestDocumentsCallerRefusals:
    def _routes(self) -> list[Any]:
        return [
            path("write/", _view(ServiceCreateView, _write(_Signed()))),
            path("read/", _view(SelectorListView, _read(_Signed()))),
            *_choosing_urls(),
        ]

    def test_answered_true_each_surface_documents_both(self) -> None:
        enable_openapi()
        document = _document(*self._routes())
        statuses = _statuses(document)
        assert set(statuses) == {"post /write/", "get /read/", "post /choosing/"}
        assert all({"401", "403"} <= answered for answered in statuses.values())
        assert {"PermissionDenied", "NotAuthenticated"} <= _components(document)

    def test_answered_false_leaves_neither_a_status_nor_a_component(self) -> None:
        enable_openapi(schema_class=_NoCallerRefusals)
        document = _document(*self._routes())
        statuses = _statuses(document)
        assert set(statuses) == {"post /write/", "get /read/", "post /choosing/"}
        assert not any({"401", "403"} & answered for answered in statuses.values())
        assert not {"PermissionDenied", "NotAuthenticated"} & _components(document)

    def test_answered_false_keeps_a_403_the_view_declares(self) -> None:
        enable_openapi(schema_class=_NoCallerRefusals)
        view = extend_schema(responses={403: PermissionDeniedSerializer})(
            type(
                "_View",
                (ServiceCreateView,),
                {"spec": _write(_Signed()), "authentication_classes": [BasicAuthentication]},
            )
        )
        document = _document(path("v/", view.as_view()))
        assert {"401", "403"} & _statuses(document)["post /v/"] == {"403"}
        assert {"PermissionDenied", "NotAuthenticated"} & _components(document) == {
            "PermissionDenied"
        }

    def test_answered_true_documents_a_spec_that_admits_everyone(self) -> None:
        class _Always(ServiceAutoSchema):
            def documents_caller_refusals(self, spec: Any) -> bool:
                return True

        enable_openapi(schema_class=_Always)
        challenged = path("a/", _view(ServiceCreateView, _write(Unrestricted())))
        silent = path(
            "b/", _view(ServiceCreateView, _write(Unrestricted()), authentication_classes=[])
        )
        statuses = _statuses(_document(challenged, silent))
        assert {"401", "403"} & statuses["post /a/"] == {"401", "403"}
        assert {"401", "403"} & statuses["post /b/"] == {"403"}

    @pytest.mark.parametrize(
        ("checks", "documented"),
        [
            ((Unrestricted(),), False),
            ((_Signed(),), True),
            ((Unrestricted(), _Signed()), True),
        ],
        ids=["unrestricted", "a check", "unrestricted beside a check"],
    )
    @pytest.mark.parametrize("build", [_write, _read], ids=["service", "selector"])
    def test_by_default_answers_whether_a_check_may_refuse(
        self, build: Any, checks: tuple[PermissionCheck, ...], documented: bool
    ) -> None:
        assert ServiceAutoSchema().documents_caller_refusals(build(*checks)) is documented


@pytest.mark.parametrize("name", ["resolve_selector_spec", "resolve_service_spec"])
def test_the_resolvers_a_subclass_reads_its_spec_with_are_exported(name: str) -> None:
    assert name in django_spec_rest.openapi.__all__
    assert callable(getattr(django_spec_rest.openapi, name))


def test_a_subclass_reads_the_served_spec_with_the_resolvers() -> None:
    write, read = _write(Unrestricted()), _read(Unrestricted())
    served: dict[str, Any] = {}

    class _Reading(ServiceAutoSchema):
        def get_response_serializers(self) -> Any:
            package = django_spec_rest.openapi
            served[self.path] = (
                package.resolve_service_spec(self.view),
                package.resolve_selector_spec(self.view),
            )
            return super().get_response_serializers()

    enable_openapi(schema_class=_Reading)
    _document(
        path("a/", _view(ServiceCreateView, write)), path("b/", _view(SelectorListView, read))
    )
    assert served == {"/a/": (write, None), "/b/": (None, read)}
