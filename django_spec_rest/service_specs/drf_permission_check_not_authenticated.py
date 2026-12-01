from __future__ import annotations

from typing import Any

from django_service_specs.authorization.permission_check import PermissionCheck
from django_service_specs.authorization.permission_check_denied import PermissionCheckDenied
from django_service_specs.types.denial_stage import DenialStage

from django_spec_rest.service_specs.drf_not_authenticated import DRFNotAuthenticated


class DRFPermissionCheckNotAuthenticated(PermissionCheckDenied, DRFNotAuthenticated):
    """A DRF permission class refused a caller nobody authenticated: ``PermissionCheckDenied``, 401.

    What
    [`DRFPermissionCheck`][django_spec_rest.service_specs.drf_permission_check.DRFPermissionCheck]
    raises where the request's authenticators recognised nobody, carrying the
    ``check``, ``spec`` and ``stage`` the kernel sets on its own denial, as
    [`DRFPermissionCheckDenied`][django_spec_rest.service_specs.drf_permission_check_denied.DRFPermissionCheckDenied]
    does. Otherwise it is the
    [`DRFNotAuthenticated`][django_spec_rest.service_specs.drf_not_authenticated.DRFNotAuthenticated]
    this package raised before: DRF's wording, and the 401 with the first
    authenticator's challenge. Only ``DRFNotAuthenticated``'s ``__init__`` runs.
    """

    def __init__(self, *, check: PermissionCheck, spec: Any, stage: DenialStage) -> None:
        DRFNotAuthenticated.__init__(self)
        self.check: PermissionCheck = check
        self.spec: Any = spec
        self.stage: DenialStage | None = stage
