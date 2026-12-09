from __future__ import annotations

from typing import Any

import django_filters
import pytest
from django_service_specs import (
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    Unrestricted,
    build_call_context,
    call_transport,
)
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.pagination import CursorPagination, LimitOffsetPagination, PageNumberPagination
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory, override_settings
from rest_framework.versioning import (
    AcceptHeaderVersioning,
    HostNameVersioning,
    NamespaceVersioning,
    QueryParameterVersioning,
    URLPathVersioning,
)

from django_spec_rest import REST_TRANSPORT
from django_spec_rest.selectors.utils import drf_query_keys, kernel_query
from tests.testapp.models import Post

_REST = build_call_context(REST_TRANSPORT)


class _View:
    def __init__(
        self,
        paginator: Any = None,
        filter_backends: tuple[Any, ...] = (),
        versioning_class: Any = None,
    ) -> None:
        self.paginator = paginator
        self.filter_backends = filter_backends
        self.versioning_class = versioning_class


class _SizedPages(PageNumberPagination):
    page_size_query_param = "size"


class _RenamedVersion(QueryParameterVersioning):
    version_param = "v"


class _OwnFilter:
    """A project's backend, spelling its key DRF's way."""

    tenant_param = "tenant"
    blank_param = ""
    # Truthy and spelled ``*_param``, but no key: holds the ``isinstance(value, str)``
    # conjunct in ``drf_query_keys``, which a bare truthiness test would let through.
    page_limit_param = 25
    unrelated = "not a key"


@pytest.mark.parametrize(
    ("view", "keys"),
    [
        (_View(), {"format"}),
        (_View(PageNumberPagination()), {"format", "page"}),
        (_View(_SizedPages()), {"format", "page", "size"}),
        (_View(LimitOffsetPagination()), {"format", "limit", "offset"}),
        (_View(CursorPagination()), {"format", "cursor"}),
        (_View(filter_backends=(OrderingFilter, SearchFilter)), {"format", "ordering", "search"}),
        (_View(filter_backends=(_OwnFilter,)), {"format", "tenant"}),
        (_View(versioning_class=QueryParameterVersioning), {"format", "version"}),
        (_View(versioning_class=_RenamedVersion), {"format", "v"}),
        (_View(versioning_class=URLPathVersioning), {"format"}),
        (_View(versioning_class=AcceptHeaderVersioning), {"format"}),
        (_View(versioning_class=NamespaceVersioning), {"format"}),
        (_View(versioning_class=HostNameVersioning), {"format"}),
    ],
)
def test_drf_query_keys(view: _View, keys: set[str]) -> None:
    """A ``None`` key, ``PageNumberPagination``'s unset ``page_size_query_param``, names none."""
    assert drf_query_keys(view) == keys


@override_settings(REST_FRAMEWORK={"URL_FORMAT_OVERRIDE": None})
def test_no_format_override_names_no_format_key() -> None:
    assert drf_query_keys(_View()) == frozenset()


def _spec(*reads: Parameter) -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.LIST,
        selector=lambda **_: [],
        reads=Parameters.of(*reads),
        permissions=(Unrestricted(),),
    )


def _request(query: str) -> Request:
    return Request(APIRequestFactory().get("/?" + query))


def test_kernel_query_drops_drf_s_keys_and_keeps_the_rest() -> None:
    request = _request("page=2&format=json&ordering=-id&q=x&q=y")
    view = _View(PageNumberPagination(), (OrderingFilter,))
    query = kernel_query(view, _spec(), request, _REST)
    assert dict(query.lists()) == {"q": ["x", "y"]}
    # A copy: the paginator and the backends still read the request's own.
    assert request.query_params["page"] == "2"


def test_a_read_named_like_a_drf_key_is_still_the_spec_s() -> None:
    query = kernel_query(
        _View(PageNumberPagination()),
        _spec(Parameter("page", "integer", required=True)),
        _request("page=2&format=json"),
        _REST,
    )
    assert dict(query.lists()) == {"page": ["2"]}


class _PageOffRest(django_filters.FilterSet):
    page = django_filters.NumberFilter(field_name="views")

    class Meta:
        model = Post
        fields: list[str] = []

    @classmethod
    def filters_for_call(cls, *, call_context: dict[str, Any]) -> tuple[str, ...]:
        return () if call_transport(call_context) == REST_TRANSPORT else tuple(cls.base_filters)


def test_a_filter_named_like_a_drf_key_left_out_of_the_call_is_drf_s() -> None:
    spec = SelectorSpec(
        kind=SelectorKind.LIST,
        selector=lambda **_: Post.objects.all(),
        permissions=(Unrestricted(),),
        filter_set=_PageOffRest,
    )
    query = kernel_query(_View(PageNumberPagination()), spec, _request("page=2"), _REST)
    assert dict(query.lists()) == {}
