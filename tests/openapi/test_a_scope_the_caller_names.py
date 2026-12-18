from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from django.urls import path
from django_service_specs import (
    ContextArguments,
    Parameter,
    Parameters,
    SelectorKind,
    ServiceSpec,
    Unrestricted,
)
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.validation import validate_schema

from django_spec_rest import SelectorRetrieveView, ServiceCreateView
from django_spec_rest.openapi import enable_openapi
from tests.recipes.caller_picks_the_scope import (
    CLUB,
    CLUB_POSTS,
    NEW_CLUB_POST,
    ClubPostsByCallerView,
    ClubPostsView,
    NewClubPostByCallerView,
    club_view,
)

_TITLED = ServiceSpec(
    service=lambda *, title, view: None,
    reads=Parameters.of(Parameter("title", "string", required=True)),
    permissions=(Unrestricted(),),
    context_arguments=CLUB,
)
_ONE = dataclasses.replace(CLUB_POSTS, kind=SelectorKind.RETRIEVE, context_arguments=CLUB)
_OPTIONAL = NEW_CLUB_POST.derive(
    context_arguments=ContextArguments(
        parameters=Parameters.of(Parameter("club", "integer")), build=club_view
    )
)
_CLUB = {"type": "object", "properties": {"club": {"type": "integer"}}, "required": ["club"]}
_NOT_FOUND = {"$ref": "#/components/schemas/ServiceNotFound"}


@pytest.fixture(scope="module")
def document() -> dict[str, Any]:
    enable_openapi()
    patterns = [
        path("posts/", ClubPostsByCallerView.as_view()),
        path("clubs/<int:club>/posts/", ClubPostsByCallerView.as_view()),
        path("one/", SelectorRetrieveView.as_view(spec=_ONE)),
        path("new/", NewClubPostByCallerView.as_view()),
        path("clubs/<int:club>/new/", NewClubPostByCallerView.as_view()),
        path("optional/", ServiceCreateView.as_view(spec=_OPTIONAL)),
        path("titled/", ServiceCreateView.as_view(spec=_TITLED)),
        path("original/", ClubPostsView.as_view()),
    ]
    schema = SchemaGenerator(patterns=patterns).get_schema(request=None, public=True)
    validate_schema(schema)
    return schema


def _parameters(document: dict[str, Any], route: str, method: str = "get") -> list[Any]:
    return [
        (p["name"], p["in"], p.get("required", False), p["schema"])
        for p in document["paths"][route][method].get("parameters", [])
    ]


def _body(document: dict[str, Any], route: str) -> Any:
    return document["paths"][route]["post"]["requestBody"]["content"]["application/json"]


def test_a_read_lists_the_scope_as_a_required_query_parameter(document: dict[str, Any]) -> None:
    for route in ("/posts/", "/one/"):
        assert _parameters(document, route) == [("club", "query", True, {"type": "integer"})]


def test_a_route_capturing_the_scope_lists_it_in_the_path_alone(document: dict[str, Any]) -> None:
    captured = _parameters(document, "/clubs/{club}/posts/")
    assert captured == [("club", "path", True, {"type": "integer"})]


def test_a_write_s_body_lists_the_scope_ahead_of_its_serializer(document: dict[str, Any]) -> None:
    body = _body(document, "/new/")
    assert body["schema"] == {"allOf": [_CLUB, {"$ref": "#/components/schemas/PostRow"}]}
    assert document["paths"]["/new/"]["post"]["requestBody"]["required"] is True


def test_a_write_with_no_serializer_lists_the_scope_first(document: dict[str, Any]) -> None:
    schema = _body(document, "/titled/")["schema"]
    assert (list(schema["properties"]), schema["required"]) == (
        ["club", "title"],
        ["club", "title"],
    )


def test_a_scope_that_finds_no_row_is_documented_as_404(document: dict[str, Any]) -> None:
    served = {"/posts/": "get", "/one/": "get", "/new/": "post", "/titled/": "post"}
    for route, method in served.items():
        answer = document["paths"][route][method]["responses"]["404"]
        assert answer["content"]["application/json"]["schema"] == _NOT_FOUND, route


def test_the_original_spec_s_route_documents_no_scope(document: dict[str, Any]) -> None:
    operation = document["paths"]["/original/"]["get"]
    assert ("parameters", "404") not in operation and "404" not in operation["responses"]
    assert "parameters" not in operation


def test_a_write_route_capturing_the_scope_keeps_the_serializer_s_body(
    document: dict[str, Any],
) -> None:
    body = _body(document, "/clubs/{club}/new/")
    assert body["schema"] == {"$ref": "#/components/schemas/PostRow"}


def test_an_optional_scope_does_not_demand_the_body(document: dict[str, Any]) -> None:
    request = document["paths"]["/optional/"]["post"]["requestBody"]
    optional = {key: value for key, value in _CLUB.items() if key != "required"}
    assert request["content"]["application/json"]["schema"]["allOf"][0] == optional
    assert "required" not in request
