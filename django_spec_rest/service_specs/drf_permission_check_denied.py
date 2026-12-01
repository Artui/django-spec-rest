from __future__ import annotations

from typing import Any

from django_service_specs.authorization.permission_check import PermissionCheck
from django_service_specs.authorization.permission_check_denied import PermissionCheckDenied
from django_service_specs.types.denial_stage import DenialStage

from django_spec_rest.service_specs.drf_not_permitted import DRFNotPermitted


class DRFPermissionCheckDenied(PermissionCheckDenied, DRFNotPermitted):
    """A DRF permission class answered ``False``: the kernel's ``PermissionCheckDenied``, 403.

    What
    [`DRFPermissionCheck`][django_spec_rest.service_specs.drf_permission_check.DRFPermissionCheck]
    raises for a class refusing a caller who is signed in or could not have
    been, so a transport reading the kernel's ``stage`` tells a denial about
    the caller (``"caller"``, from ``has_permission``) from one about a row
    (``"target"``, from ``has_object_permission``). ``spec`` is the spec it
    was asked about, as on the kernel's own denial, and ``check`` is that
    ``DRFPermissionCheck`` itself, even inside a combinator such as ``AllOf``,
    where the kernel's own denial names the combinator.

    Otherwise it is the
    [`DRFNotPermitted`][django_spec_rest.service_specs.drf_not_permitted.DRFNotPermitted]
    this package raised before: the permission class's own ``message`` and
    ``code``, and DRF's 403. Only ``DRFNotPermitted``'s ``__init__`` runs,
    since the kernel's would take the check's message for the class's.
    """

    def __init__(
        self,
        *,
        check: PermissionCheck,
        spec: Any,
        stage: DenialStage,
        message: str | None = None,
        code: str | None = None,
    ) -> None:
        DRFNotPermitted.__init__(self, message, code)
        self.check: PermissionCheck = check
        self.spec: Any = spec
        self.stage: DenialStage | None = stage
