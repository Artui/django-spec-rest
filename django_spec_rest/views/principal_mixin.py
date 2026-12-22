from __future__ import annotations

import dataclasses
from typing import Any

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import Http404
from django_service_specs.authorization.not_permitted import NotPermitted
from django_service_specs.specs.selector_spec import SelectorSpec
from django_service_specs.specs.service_spec import ServiceSpec
from django_service_specs.types.impersonating import Impersonating
from django_service_specs.types.is_async import is_async
from django_service_specs.types.unset import UNSET
from rest_framework import exceptions
from rest_framework.request import Request

from django_spec_rest.service_specs.drf_not_authenticated import DRFNotAuthenticated
from django_spec_rest.service_specs.drf_not_permitted import DRFNotPermitted
from django_spec_rest.service_specs.permission_denied import permission_denied
from django_spec_rest.service_specs.request_principal import request_principal
from django_spec_rest.service_specs.translate_dispatch_errors import translate_dispatch_errors
from django_spec_rest.types.discriminated_action import DiscriminatedAction
from django_spec_rest.views.utils import _served_spec


@dataclasses.dataclass
class _Seat:
    """What the hook answered for one request, or what it refused with."""

    request: Request
    principal: Any = UNSET
    refusal: Exception | None = None


class PrincipalMixin:
    """The ``get_principal`` hook every view and viewset mixin of this package carries.

    It is asked once per request, as soon as DRF has authenticated it, so whatever
    first reads ``request.user`` reads the person the request runs as: ``initial()``,
    ``permission_classes``, the throttles, ``get_queryset()``, a handler. List a mixin
    of this package before DRF's own view: behind it the hook is never seated, and the
    first call is ``ImproperlyConfigured``.
    """

    _seat: _Seat | None = None

    @classmethod
    def as_view(cls, *args: Any, **initkwargs: Any) -> Any:
        hook = initkwargs.get("get_principal", cls.get_principal)
        if not callable(hook) or is_async(hook):
            raise ImproperlyConfigured(
                f"{cls.__name__}.get_principal must be a sync callable taking the request: the "
                "view calls it without awaiting it. Define it with def."
            )
        own = PrincipalMixin.get_principal
        if "get_principal" not in initkwargs and cls.get_principal is own:
            # Ignored, it would run as request.user (TestAHookListedAfterTheView).
            for later in cls.__mro__[cls.__mro__.index(PrincipalMixin) + 1 :]:
                if vars(later).get("get_principal", own) is not own:
                    name = later.__name__
                    raise ImproperlyConfigured(
                        f"{cls.__name__} lists {name} after django-spec-rest's view, so its "
                        f"get_principal() is never asked. List {name} before the view."
                    )
        return super().as_view(*args, **initkwargs)  # ty: ignore[missing-attribute]

    def get_principal(self, request: Request) -> Any:
        """Whom this request runs as: a user, an ``ActingFor`` or an ``Impersonating``.

        ``request.user`` unless overridden, or handed to ``as_view(get_principal=...)`` as a
        function of the request. Inside it ``request.user`` is whom DRF authenticated. An
        ``Impersonating`` makes its subject ``request.user`` once
        ``SERVICE_SPECS_IMPERSONATION_POLICY`` allows it; any other answer leaves
        ``request.user`` alone. It is sync, and may refuse with the kernel's ``NotPermitted``
        or ``PrincipalUnavailable``, or any exception DRF answers.
        """
        return request.user

    def handed_principal(self, request: Request) -> Any:
        """What ``get_principal`` answered for this request, for a second call of the view's own.

        ``request.user`` where the view has no hook. Hand it to the kernel's ``dispatch`` as
        ``principal``: ``request.user`` alone would run an impersonated call as the subject,
        with neither the policy, the spec's ``allow_impersonation`` nor ``impersonator``.
        """
        if not self._answers():
            return request.user
        seat = self._seat
        if seat is None:
            raise ImproperlyConfigured(
                f"{type(self).__name__}.get_principal() was not asked before this call, so its "
                "permission classes may have judged another person. List django-spec-rest's "
                "mixin before DRF's view in the bases, and call super().initialize_request()."
            )
        if seat.principal is UNSET and seat.refusal is None:
            if hasattr(seat.request, "_user"):
                self._ask(seat)
            else:
                seat.request._authenticate()  # ty: ignore[missing-attribute]
        if seat.refusal is not None:
            raise seat.refusal
        return seat.principal

    def initialize_request(self, request: Any, *args: Any, **kwargs: Any) -> Request:
        """DRF's request, which asks an overridden hook as soon as it is authenticated."""
        asked: Any = super().initialize_request(request, *args, **kwargs)  # ty: ignore[missing-attribute]
        if not self._answers():
            return asked
        seat = self._seat = _Seat(asked)
        authenticate = asked._authenticate

        def authenticate_and_ask() -> None:
            try:
                authenticate()
            except exceptions.APIException as refusal:
                seat.refusal = refusal
                raise
            self._ask(seat)

        asked._authenticate = authenticate_and_ask
        return asked

    def check_permissions(self, request: Request) -> None:
        """DRF's, once the hook is asked and an impersonation no served spec allows is refused."""
        if self._seat is not None:
            principal = self.handed_principal(request)
            if isinstance(principal, Impersonating) and self._refuses_impersonation(request):
                raise DRFNotPermitted()
        super().check_permissions(request)  # ty: ignore[missing-attribute]

    def _refuses_impersonation(self, request: Request) -> bool:
        """Whether every spec ``request`` could run declares ``allow_impersonation=False``."""
        served = None if request.method == "OPTIONS" else _served_spec(self)
        specs = served.specs.values() if isinstance(served, DiscriminatedAction) else (served,)
        return all(
            isinstance(spec, ServiceSpec | SelectorSpec) and not spec.allow_impersonation
            for spec in specs
        )

    def _answers(self) -> bool:
        """Whether a subclass or ``as_view()`` gave the hook an answer of its own."""
        return getattr(self.get_principal, "__func__", None) is not PrincipalMixin.get_principal

    def _ask(self, seat: _Seat) -> None:
        """Ask and keep; a hand-set user is never re-authenticated (test_a_user_the_view_set)."""
        seat.refusal = ImproperlyConfigured(
            f"{type(self).__name__}.get_principal() asked for its own answer. Read request.user "
            "inside the hook, and run no spec there."
        )
        try:
            with translate_dispatch_errors():
                answered = self.get_principal(seat.request)
            try:
                seat.principal = request_principal(seat.request, answered)
            except NotPermitted as refusal:
                if "_authenticator" in vars(seat.request):
                    denied = permission_denied(seat.request)
                    if isinstance(denied, DRFNotAuthenticated):
                        raise denied from refusal
                raise
        except Http404:
            seat.refusal = exceptions.NotFound()
            raise
        except PermissionDenied:
            seat.refusal = exceptions.PermissionDenied()
            raise
        except Exception as refusal:
            seat.refusal = refusal
            raise
        seat.refusal = None
