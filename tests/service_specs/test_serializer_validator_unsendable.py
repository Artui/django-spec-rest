from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django_service_specs import (
    Grant,
    InvalidArguments,
    Parameters,
    ServiceSpec,
    UnknownArguments,
    Unrestricted,
    ValidationContext,
    Validator,
    dispatch,
)
from rest_framework import serializers

from django_spec_rest.service_specs.serializer_validator import SerializerValidator

_OPEN = (Unrestricted(),)
_EXCLUDED = frozenset({"tenant", "region"})


class _RequiredTenantIn(serializers.Serializer):
    title = serializers.CharField()
    tenant = serializers.CharField()


class _OptionalExcludedIn(serializers.Serializer):
    title = serializers.CharField()
    tenant = serializers.CharField(required=False)
    region = serializers.CharField(default="x")


class _ReadOnlyExcludedIn(serializers.Serializer):
    title = serializers.CharField()
    tenant = serializers.CharField(read_only=True)


class _RequiredUserIn(serializers.Serializer):
    title = serializers.CharField()
    user = serializers.PrimaryKeyRelatedField(queryset=User.objects.all())


class _HiddenUserIn(serializers.Serializer):
    title = serializers.CharField()
    user = serializers.HiddenField(default=serializers.CurrentUserDefault())


def _noop(**_: Any) -> None:
    return None


def _spec(serializer: type[Any], *, excluded: frozenset[str] = _EXCLUDED, **fields: Any) -> Any:
    return ServiceSpec(
        service=_noop,
        permissions=_OPEN,
        validator=SerializerValidator(serializer, excluded=excluded),
        atomic=False,
        **fields,
    )


def _validator_of(serializer: type[Any], **fields: Any) -> SerializerValidator:
    validator = _spec(serializer, **fields).validator
    assert isinstance(validator, SerializerValidator)
    return validator


def test_a_required_field_the_validator_excludes_is_unsendable() -> None:
    """The name ``excluded`` takes out of ``parameters()`` is the one ``unsendable`` names."""
    validator = _validator_of(_RequiredTenantIn)

    assert validator.parameters().names() == frozenset({"title"})
    assert validator.unsendable == frozenset({"tenant"})


@pytest.mark.django_db
def test_a_field_named_like_a_seed_is_a_parameter_and_not_unsendable() -> None:
    """Nothing hides it: the kernel refuses the spec declaring it instead."""
    validator = SerializerValidator(_RequiredUserIn)

    assert validator.parameters().names() == frozenset({"title", "user"})
    assert validator.unsendable == frozenset()


def test_an_optional_field_is_not_unsendable() -> None:
    """A call that leaves ``tenant`` or ``region`` out validates, so neither is named."""
    assert _validator_of(_OptionalExcludedIn).unsendable == frozenset()


def test_a_read_only_field_is_not_unsendable() -> None:
    assert _validator_of(_ReadOnlyExcludedIn).unsendable == frozenset()


def test_a_field_nothing_excludes_is_a_parameter_and_not_unsendable() -> None:
    """The Validator declares ``tenant``, so a call can send it."""
    validator = _validator_of(_RequiredTenantIn, excluded=frozenset())

    assert validator.parameters().names() == frozenset({"title", "tenant"})
    assert validator.unsendable == frozenset()


def test_a_hidden_field_is_not_unsendable() -> None:
    """A ``HiddenField`` is no input at all, so a call is never asked for it."""
    assert _validator_of(_HiddenUserIn, excluded=frozenset({"user"})).unsendable == frozenset()


def test_a_partial_spec_names_the_same_fields() -> None:
    """Whether a call may leave the field out is the spec's ``partial``, not this attribute's."""
    assert _validator_of(_RequiredTenantIn, partial=True).unsendable == frozenset({"tenant"})


def test_a_many_specs_row_fields_are_read_through_the_row_serializer() -> None:
    """The Validator of a ``many`` spec holds the row serializer, so a row is what is read."""
    spec = _spec(_RequiredTenantIn, many=True)
    principal = AnonymousUser()

    for policy in (UnknownArguments.REJECT, UnknownArguments.IGNORE):
        with pytest.raises(InvalidArguments) as excinfo:
            dispatch(
                spec,
                principal=principal,
                arguments={"items": [{"title": "t", "tenant": "x"}]},
                grant=Grant(spec, principal),
                unknown_arguments=policy,
            )
        assert set(excinfo.value.detail["items"][0]) == {"tenant"}, policy
    assert _validator_of(_RequiredTenantIn, many=True).unsendable == frozenset({"tenant"})
    assert _validator_of(_RequiredTenantIn, many=True, excluded=frozenset()).unsendable == (
        frozenset()
    )


def test_a_lenient_validator_names_the_same_fields() -> None:
    """``lenient`` relaxes what is declared, not which names are declared at all."""
    validator = SerializerValidator(_RequiredTenantIn, lenient=True, excluded=_EXCLUDED)

    assert validator.parameters().names() == frozenset({"title"})
    assert validator.unsendable == frozenset({"tenant"})


def test_a_reader_holding_the_seat_reads_the_override() -> None:
    """What a transport reads off the spec's ``validator`` is this class's answer."""
    seat: Validator = _spec(_RequiredTenantIn).validator

    assert getattr(seat, "unsendable", frozenset()) == frozenset({"tenant"})


class _Bare(Validator):
    """A Validator defining only what the ABC requires, as a third party's would."""

    def parameters(self) -> Parameters:
        return Parameters.of()

    def validate(self, arguments: Mapping[str, Any], context: ValidationContext) -> dict[str, Any]:
        return dict(arguments)


def test_a_validator_that_does_not_define_it_answers_the_empty_default() -> None:
    """The kernel's ``Validator`` declares the empty default, so a reader needs no ``getattr``."""
    validator: Any = _Bare()

    assert validator.unsendable == frozenset()
