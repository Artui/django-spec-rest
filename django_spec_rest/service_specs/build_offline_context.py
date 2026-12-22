from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast
from urllib.parse import urlsplit

from django.http import HttpRequest, QueryDict
from django_service_specs.types.impersonating import Impersonating
from rest_framework.request import Request

from django_spec_rest.service_specs.copy_request import copy_request
from django_spec_rest.service_specs.put_user import put_user
from django_spec_rest.service_specs.seat_subject import seat_subject
from django_spec_rest.types.offline_context import OfflineContext
from django_spec_rest.types.offline_http_request import OfflineHttpRequest
from django_spec_rest.types.offline_service_view import OfflineServiceView


def build_offline_context(
    user: Any,
    params: Mapping[str, Any] | list[Any] | None = None,
    *,
    http_request: HttpRequest | None = None,
    action: str | None = None,
    kwargs: Mapping[str, Any] | None = None,
    query_params: Mapping[str, Any] | None = None,
    host: str | None = None,
) -> OfflineContext:
    """Build the
    [`OfflineContext`][django_spec_rest.types.offline_context.OfflineContext] for
    dispatching a spec outside an HTTP request.

    A spec written for the HTTP transport may read a DRF ``request`` or ``view``: a
    ``kwargs`` provider, a request-scoped ``FilterSet``, a serializer reading its
    context, and the DRF permission check evaluating ``permission_classes``. Off HTTP
    there is neither, so this synthesizes both; hand them to
    [`dispatch`][django_service_specs.dispatch.dispatch.dispatch] as
    ``call_context={"request": context.request, "view": context.view}``, and the
    spec keeps working when driven from an agent toolset, a management command or a
    task runner.

    Args:
        user: Set as ``request.user``, so callables and permissions that read it behave
            as on HTTP. ``request.auth`` is ``None``, set without running DRF's
            authenticators, so reading it never replaces this user: a scope
            check off DRF is the transport's to make. An
            [`ActingFor`][django_service_specs.authorization.acting_for.ActingFor]
            is ``request.user`` whole, as it is ``user`` in the call's pool, so code
            expecting one person fails rather than answers for one link. An
            [`Impersonating`][django_service_specs.types.impersonating.Impersonating]
            sets its subject, once the project's policy allows it, and stays the
            context's ``user``, the principal to hand ``dispatch``.
        params: Seeds ``request.data``, straight into DRF's parsed-data cache (a
            synthetic request has no stream to parse), for a callable that reads it.
            It is *not* what the spec validates: the kernel validates the
            ``arguments`` handed to ``dispatch`` and never reads ``request.data``.
        http_request: An ambient Django request to wrap, so its headers / ``META`` are
            available (the MCP server passes its real one); otherwise an
            [`OfflineHttpRequest`][django_spec_rest.types.offline_http_request.OfflineHttpRequest]
            is created. Either way the method is forced to ``POST``, because mutation
            callables often branch on it. **The caller keeps ownership: a request
            passed here is never written to.** What gets wrapped is a shallow copy,
            so the ``method`` / ``GET`` / ``user`` this function sets land on the copy
            alone, while ``META``, the session, the upload handlers and any body
            already read stay shared — headers and session writes behave as they do
            on HTTP, and the live request keeps its own method, query string and user
            for the rest of its cycle. Pass the request you are serving; dispatching
            several specs from one request is safe, and neither leaks into the next.
        action: The view action name, exposed on the
            [`OfflineServiceView`][django_spec_rest.types.offline_service_view.OfflineServiceView].
        kwargs: The view's ``kwargs``, the off-HTTP counterpart of a route's URL
            captures, read by any callable that declares ``view`` and reads
            ``view.kwargs``. Never merged into the call's arguments: a value the
            spec validates is an ``argument`` to ``dispatch``.
        query_params: Seeds the request's ``GET`` ``QueryDict``, the source
            ``request.query_params`` reads — how read-shaping params that are not spec
            inputs reach the serializer offline: a serializer branching on
            ``query_params``, and a request-scoped ``FilterSet`` reading
            ``self.request.query_params`` itself. Values are stringified as on
            HTTP; a list / tuple becomes a multi-valued param. **Replaces** a wrapped
            ``http_request``'s ``GET`` — on the copy that is wrapped, so the caller's
            own ``GET`` still reads its real query string afterwards.
        host: The origin the synthesized request reports, so ``build_absolute_uri`` —
            which DRF's ``FileField`` / ``HyperlinkedIdentityField`` call whenever a
            ``request`` is in the serializer context — returns real absolute URLs off
            HTTP. Accepts ``"example.com"``, ``"example.com:8000"``, or a full origin
            whose scheme decides whether links are https. There is no default: unset,
            absolute-URI building degrades to the relative URL rather than raising (see
            [`OfflineHttpRequest`][django_spec_rest.types.offline_http_request.OfflineHttpRequest]).
            **Ignored when ``http_request`` is supplied**, whose own headers are
            authoritative, so a caller can pass both unconditionally.

    Returns: The
        [`OfflineContext`][django_spec_rest.types.offline_context.OfflineContext]
        to hand to ``dispatch``.

    Raises:
        NotPermitted: ``user`` is an ``Impersonating`` the project's policy refuses.
        PrincipalUnavailable: ``user`` is an ``Impersonating`` with a deactivated person.
    """
    base: HttpRequest = (
        copy_request(http_request) if http_request is not None else _synthesize_request(host)
    )
    base.method = "POST"
    if query_params is not None:
        base.GET = _build_query_dict(query_params)  # ty: ignore[invalid-assignment]
    raw: Any = Request(base)
    drf_request: Request = cast(Request, raw)
    put_user(drf_request, None if isinstance(user, Impersonating) else user)
    seat_subject(drf_request, user)
    drf_request.auth = None
    drf_request._authenticator = None  # ty: ignore[missing-attribute]
    drf_request._full_data = params if params is not None else {}  # ty: ignore[missing-attribute]
    view = OfflineServiceView(
        request=drf_request, action=action, kwargs=dict(kwargs) if kwargs is not None else {}
    )
    return OfflineContext(user=user, request=drf_request, view=view)


def _synthesize_request(host: str | None) -> OfflineHttpRequest:
    """Build the hostless-by-default stand-in, seeding ``META`` when a host is given."""
    raw: Any = OfflineHttpRequest()
    request: OfflineHttpRequest = cast(OfflineHttpRequest, raw)
    if host is None:
        return request
    scheme, netloc = _split_host(host)
    hostname, _, port = netloc.partition(":")
    request.offline_host = netloc
    request.META["HTTP_HOST"] = netloc
    request.META["SERVER_NAME"] = hostname
    request.META["SERVER_PORT"] = port or ("443" if scheme == "https" else "80")
    request.META["wsgi.url_scheme"] = scheme
    return request


def _split_host(host: str) -> tuple[str, str]:
    """Split ``host`` into ``(scheme, netloc)``, defaulting the scheme to ``http``."""
    if "//" not in host:
        return ("http", host.strip("/"))
    split = urlsplit(host)
    return (split.scheme or "http", split.netloc)


def _build_query_dict(query_params: Mapping[str, Any]) -> QueryDict:
    """Build an immutable ``QueryDict`` from a mapping, mirroring an HTTP ``GET``."""
    query_dict = QueryDict(mutable=True)
    for key, value in query_params.items():
        if isinstance(value, (list, tuple)):
            query_dict.setlist(key, [str(item) for item in value])
        else:
            query_dict[key] = str(value)
    query_dict._mutable = False
    return query_dict
