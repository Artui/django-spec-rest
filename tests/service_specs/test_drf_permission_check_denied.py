from __future__ import annotations

from django_service_specs import PermissionCheckDenied, Unrestricted
from rest_framework.exceptions import ErrorDetail, PermissionDenied

from django_spec_rest.service_specs.drf_not_permitted import DRFNotPermitted
from django_spec_rest.service_specs.drf_permission_check_denied import DRFPermissionCheckDenied

_CHECK = Unrestricted()


def test_it_is_the_kernel_s_check_denial_and_drf_s_permission_denied() -> None:
    assert issubclass(DRFPermissionCheckDenied, PermissionCheckDenied)
    assert issubclass(DRFPermissionCheckDenied, DRFNotPermitted)
    assert issubclass(DRFPermissionCheckDenied, PermissionDenied)


def test_it_carries_the_check_the_spec_and_the_stage() -> None:
    spec = object()
    exc = DRFPermissionCheckDenied(check=_CHECK, spec=spec, stage="target")
    assert (exc.check, exc.spec, exc.stage) == (_CHECK, spec, "target")


def test_the_class_s_message_and_code_not_the_check_s() -> None:
    exc = DRFPermissionCheckDenied(
        check=_CHECK, spec=None, stage="caller", message="Members only.", code="members"
    )
    assert exc.message == "Members only."
    assert isinstance(exc.detail, ErrorDetail)
    assert (exc.detail, exc.get_codes(), exc.status_code) == ("Members only.", "members", 403)


def test_with_no_message_it_is_the_kernel_s_default() -> None:
    exc = DRFPermissionCheckDenied(check=_CHECK, spec=None, stage="caller")
    assert exc.message == "You do not have permission to perform this action."
    assert exc.get_codes() == "permission_denied"
