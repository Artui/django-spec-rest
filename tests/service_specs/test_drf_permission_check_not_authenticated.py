from __future__ import annotations

from django_service_specs import PermissionCheckDenied, Unrestricted
from rest_framework.exceptions import NotAuthenticated, PermissionDenied
from rest_framework.permissions import BasePermission

from django_spec_rest.service_specs.drf_not_authenticated import DRFNotAuthenticated
from django_spec_rest.service_specs.drf_permission_check_not_authenticated import (
    DRFPermissionCheckNotAuthenticated,
)

_CHECK = Unrestricted()


def test_it_is_the_kernel_s_check_denial_and_drf_s_not_authenticated() -> None:
    assert issubclass(DRFPermissionCheckNotAuthenticated, PermissionCheckDenied)
    assert issubclass(DRFPermissionCheckNotAuthenticated, DRFNotAuthenticated)
    assert issubclass(DRFPermissionCheckNotAuthenticated, NotAuthenticated)
    assert not issubclass(DRFPermissionCheckNotAuthenticated, PermissionDenied)


def test_it_carries_the_check_the_spec_and_the_stage_with_drf_s_401() -> None:
    spec = object()
    exc = DRFPermissionCheckNotAuthenticated(check=_CHECK, spec=spec, stage="caller")
    assert (exc.check, exc.spec, exc.stage) == (_CHECK, spec, "caller")
    assert exc.message == "Authentication credentials were not provided."
    assert (exc.get_codes(), exc.status_code) == ("not_authenticated", 401)


class _Worded(BasePermission):
    message = "X"
    code = "x"


def test_it_keeps_drf_s_own_message_whatever_the_class_says() -> None:
    exc = DRFPermissionCheckNotAuthenticated(check=_Worded(), spec=object(), stage="target")
    assert exc.message == "Authentication credentials were not provided."
    assert exc.get_codes() == "not_authenticated"
