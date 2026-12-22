from __future__ import annotations

from typing import Any, Final

from django_service_specs.authorization.unrestricted import Unrestricted
from django_service_specs.dispatch.authorize import authorize
from django_service_specs.specs.selector_spec import SelectorSpec
from django_service_specs.types.impersonating import Impersonating
from django_service_specs.types.selector_kind import SelectorKind

from django_spec_rest.service_specs.put_user import put_user

_ANY_CALL: Final = SelectorSpec(
    kind=SelectorKind.LIST, selector=lambda: (), permissions=(Unrestricted(),)
)
"""A spec that refuses nobody itself, so authorizing it asks the impersonation policy alone."""


def seat_subject(request: Any, principal: Any) -> None:
    """Make an impersonation's subject ``request``'s user, once the project's policy allows it."""
    if not isinstance(principal, Impersonating) or request.user is principal.subject:
        return
    authorize(_ANY_CALL, principal)
    put_user(request, principal.subject)
