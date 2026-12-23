from __future__ import annotations

import inspect
from collections.abc import Mapping
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django_service_specs.types.is_async import is_async

from django_spec_rest.types.discriminated_action import DiscriminatedAction
from django_spec_rest.views.spec_validation.refuse_a_stray_variant import _KEYWORD_KINDS
from django_spec_rest.views.spec_validation.utils import _refuse_positional_only

# Keys the dispatching handler offers a ``DiscriminatedAction``'s discriminator.
_DISCRIMINATOR_KEYS = frozenset({"request", "data", "user", "view", "call_context"})


def validate_discriminated_action(action: DiscriminatedAction, *, label: str) -> None:
    """Refuse the shape of a ``DiscriminatedAction`` no request could be served through."""
    specs: Any = action.specs
    if not isinstance(specs, Mapping) or not specs:
        raise ImproperlyConfigured(
            f"{label}: a DiscriminatedAction must map each key to a ServiceSpec, and has no "
            "variants to choose from."
        )
    strays = [key for key in specs if not isinstance(key, str)]
    if strays:
        raise ImproperlyConfigured(
            f"{label}: a DiscriminatedAction's keys are strings, and these are not: {strays}."
        )
    for key, variant in specs.items():
        if variant is None:
            raise ImproperlyConfigured(
                f"{label}[{key!r}]: a DiscriminatedAction's variants are ServiceSpecs, and this "
                "is None."
            )
    discriminator: Any = action.discriminator
    if not callable(discriminator):
        raise ImproperlyConfigured(
            f"{label}: `discriminator` must be a callable answering one of {sorted(specs)}, got "
            f"{type(discriminator).__name__}."
        )
    if is_async(discriminator):
        raise ImproperlyConfigured(
            f"{label}: `discriminator` is async, and nothing on this route awaits it. Declare "
            "it with `def`."
        )
    _refuse_positional_only(discriminator, label=label, seat="discriminator")
    named = {
        name
        for name, parameter in inspect.signature(discriminator).parameters.items()
        if parameter.kind in _KEYWORD_KINDS
    }
    unknown = named - _DISCRIMINATOR_KEYS
    if unknown:
        raise ImproperlyConfigured(
            f"{label}: `discriminator` declares parameter(s) {sorted(unknown)} the framework "
            f"can't supply — declare only a subset of {sorted(_DISCRIMINATOR_KEYS)}, and "
            "`**kwargs` for the rest."
        )
