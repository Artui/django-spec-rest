from __future__ import annotations

import dataclasses
import datetime
import decimal
import enum
import functools
import json
import sys
import typing
import uuid
from collections.abc import Callable
from typing import Any, ClassVar, Literal, NamedTuple

import jsonschema
import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models, transaction
from django.test import override_settings
from django_service_specs.authorization.unrestricted import Unrestricted
from django_service_specs.dispatch.audience_projection_for_spec import (
    audience_projection_for_spec,
)
from django_service_specs.output.field_marking import FieldMarking
from django_service_specs.output.output import OutputField
from django_service_specs.output.project_payload import project_payload
from django_service_specs.schema.output_schema import output_schema
from django_service_specs.schema.spec_output_schema import spec_output_schema
from django_service_specs.specs.selector_spec import SelectorSpec
from django_service_specs.types.selector_kind import SelectorKind
from rest_framework import serializers
from rest_framework.utils.encoders import JSONEncoder
from rest_framework_dataclasses.serializers import DataclassSerializer

from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.types.field_marking import MARKING
from django_spec_rest.types.json_schema_registry import JsonSchemaRegistry


class Status(models.TextChoices):
    PENDING = "pending", "Awaiting review"
    PAID = "paid", "Paid"


@dataclasses.dataclass
class Money:
    amount: decimal.Decimal
    currency: str | None


class Point(NamedTuple):
    x: int


@dataclasses.dataclass
class Pair:
    v: tuple[int, str]
    rest: tuple[int, ...]


@dataclasses.dataclass
class Holder:
    one: Pair


@dataclasses.dataclass
class Maybe:
    v: tuple[int, str] | None


@dataclasses.dataclass
class Frozen:
    v: typing.Final[tuple[int, str]]


@dataclasses.dataclass
class Node:
    v: tuple[int, str]
    next: Node | None


@dataclasses.dataclass
class Secret:
    token: str = dataclasses.field(metadata={"serializer_kwargs": {"style": {MARKING: "hidden"}}})


class PairSerializer(DataclassSerializer):
    class Meta:
        dataclass = Pair


class ClaimedPairSerializer(DataclassSerializer):
    v = serializers.ListField(child=serializers.IntegerField())

    class Meta:
        dataclass = Pair


class WrappingSerializer(serializers.Serializer):
    one = PairSerializer()


class BareMarkedSerializer(serializers.Serializer):
    token = serializers.CharField(style={MARKING: "hidden"})


class LinkSerializer(serializers.Serializer):
    href = serializers.CharField()
    token = serializers.CharField(style={MARKING: FieldMarking.hidden()})


class CodeField(serializers.IntegerField): ...


STRING_INTEGERS = JsonSchemaRegistry(fields=((serializers.IntegerField, {"type": "string"}),))

LINK = {
    "type": "object",
    "properties": {"href": {"type": "string"}, "token": {"type": "string"}},
    "required": ["href", "token"],
}


def _serializer(method: Any, **field_kwargs: Any) -> type[serializers.Serializer]:
    class _Out(serializers.Serializer):
        total = serializers.SerializerMethodField(**field_kwargs)
        get_total = method

    return _Out


def _field(method: Any, **options: Any) -> OutputField:
    (field,) = SerializerPresenter(_serializer(method), **options).output()
    return field


def _schema(method: Any, **options: Any) -> dict[str, Any]:
    """What a tool's ``outputSchema`` says of a field whose value ``method`` returns."""
    output = SerializerPresenter(_serializer(method), **options).output()
    return output_schema(output)["properties"]["total"]


def _spec(method: Any) -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=lambda: None,
        presenter=SerializerPresenter(_serializer(method)),
        permissions=(Unrestricted(),),
    )


def _hinted(hint: Any) -> Callable[..., Any]:
    def get_total(self: Any, obj: Any) -> Any:
        raise AssertionError("A description calls no method.")

    get_total.__annotations__ = {"return": hint}
    return get_total


def _annotated(override: Any, hint: Any = None) -> Callable[..., Any]:
    """A method under drf-spectacular's own decorator, for the tests that need it installed."""
    utils = pytest.importorskip("drf_spectacular.utils")
    return utils.extend_schema_field(override)(_hinted(hint))


# -- The return hint -----------------------------------------------------------


@pytest.mark.parametrize(
    ("hint", "expected"),
    [
        (int, {"type": "integer"}),
        ("int", {"type": "integer"}),
        (bool, {"type": "boolean"}),
        (float, {"type": "number"}),
        (str, {"type": "string"}),
        (decimal.Decimal, {"type": "string", "format": "decimal"}),
        (datetime.datetime, {"type": "string", "format": "date-time"}),
        (datetime.timedelta, {"type": "string"}),
        (uuid.UUID, {"type": "string"}),
        (typing.Annotated[int, "cents"], {"type": "integer"}),
        (int | None, {"type": ["integer", "null"]}),
        ("typing.Optional[int]", {"type": ["integer", "null"]}),
        (dict[str, Any], {"type": "object"}),
        (list[int], {"type": "array", "items": {"type": "integer"}}),
        (list[int | None], {"type": "array", "items": {"type": ["integer", "null"]}}),
        (list, {"type": "array", "items": {}}),
        (tuple[int, ...], {"type": "array", "items": {"type": "integer"}}),
        (Literal["a", "b"], {"type": "string", "enum": ["a", "b"]}),
        (
            Money,
            {
                "type": "object",
                "properties": {
                    "amount": {"type": "string", "format": "decimal"},
                    "currency": {"type": ["string", "null"]},
                },
                "required": ["amount", "currency"],
            },
        ),
    ],
    ids=str,
)
def test_a_return_hint_is_the_field_s_type(hint: Any, expected: dict[str, Any]) -> None:
    assert _schema(_hinted(hint)) == expected


@pytest.mark.parametrize(
    "hint", [tuple[int, str], tuple[int, str] | None, "typing.Optional[tuple[int, str]]"], ids=str
)
def test_a_tuple_typed_by_position_states_no_element_type(hint: Any) -> None:
    # ``(1, "a")`` is what the hint allows, and an array of integers refuses it.
    assert _schema(_hinted(hint))["items"] == {}


PAIR = {"v": [1, "a"], "rest": [2]}


@pytest.mark.parametrize("through", ["hint", "override"])
@pytest.mark.parametrize(
    ("hint", "value"),
    [
        (Pair, PAIR),
        (Pair | None, PAIR),
        (list[Pair], [PAIR]),
        (Holder, {"one": PAIR}),
        (list[Holder], [{"one": PAIR}]),
        (Maybe, {"v": [1, "a"]}),
        (Frozen, {"v": [1, "a"]}),
        (tuple[int, str] | None, [1, "a"]),
        (tuple[Pair, str], [PAIR, "a"]),
    ],
    ids=str,
)
def test_a_tuple_typed_by_position_states_no_element_type_at_any_depth(
    hint: Any, value: Any, through: str
) -> None:
    method = _hinted(hint) if through == "hint" else _annotated(hint)

    jsonschema.validate(value, _schema(method))


def test_a_tuple_of_one_type_keeps_its_element_type_below_the_top() -> None:
    properties = _schema(_hinted(Holder))["properties"]["one"]["properties"]

    assert properties["rest"] == {"type": "array", "items": {"type": "integer"}}
    assert properties["v"] == {"type": "array", "items": {}}


def test_a_dataclass_that_refers_to_itself_keeps_its_type_and_ends() -> None:
    schema = _schema(_hinted(Node))

    depth = 0
    while "properties" in schema:
        assert schema["properties"]["v"] == {"type": "array", "items": {}}
        depth, schema = depth + 1, schema["properties"]["next"]
    assert (depth, schema) == (4, {"type": ["object", "null"]})


@pytest.mark.parametrize(
    ("override", "value"),
    [
        (PairSerializer, PAIR),
        (PairSerializer(many=True), [PAIR]),
        (WrappingSerializer, {"one": PAIR}),
    ],
    ids=str,
)
def test_a_dataclass_serializer_an_override_names_states_no_element_type(
    override: Any, value: Any
) -> None:
    jsonschema.validate(value, _schema(_annotated(override)))


def test_a_field_is_untyped_by_the_attribute_it_reads_not_by_its_name() -> None:
    @dataclasses.dataclass
    class Renamed:
        v: tuple[int, str]
        shown: list[int]

    class RenamedSerializer(DataclassSerializer):
        class Meta:
            dataclass = Renamed
            fields = ("shown",)
            extra_kwargs: ClassVar = {"shown": {"source": "v"}}

    jsonschema.validate({"shown": [1, "a"]}, _schema(_annotated(RenamedSerializer)))


def test_a_field_a_dataclass_serializer_declares_is_its_author_s_claim() -> None:
    schema = _schema(_annotated(ClaimedPairSerializer))

    assert schema["properties"]["v"] == {"type": "array", "items": {"type": "integer"}}


@pytest.mark.parametrize("declaration", [Pair, PairSerializer], ids=str)
def test_a_dataclass_outside_a_method_field_keeps_its_element_type(declaration: Any) -> None:
    schema = output_schema(SerializerPresenter(declaration).output())

    assert schema["properties"]["v"] == {"type": "array", "items": {"type": "integer"}}


def test_an_enum_is_its_values_under_the_labels_a_person_reads() -> None:
    class Level(enum.Enum):
        LOW = 1
        HIGH = 2

    assert _field(_hinted(Status)).choices == (("pending", "Awaiting review"), ("paid", "Paid"))
    # A plain enum's member name is no label, so the value stands for itself.
    assert _schema(_hinted(Level)) == {"type": "integer", "enum": [1, 2]}


def test_a_parameter_s_unresolvable_hint_does_not_hide_the_return_s() -> None:
    method = _hinted("int")
    method.__annotations__["obj"] = "OnlyATypeCheckerImportsThis"

    assert _schema(method) == {"type": "integer"}


def test_a_decorated_or_partial_method_is_read_as_the_function_it_wraps() -> None:
    # The decorator's wrapper is defined in ``contextlib``, which has no ``Money``.
    assert _schema(transaction.atomic(_hinted("Money"))) == _schema(_hinted(Money))
    assert _schema(functools.partialmethod(_hinted(int))) == {"type": "integer"}


def _elsewhere(source: str, **names: Any) -> dict[str, Any]:
    """``source`` run as another module's code, one that does not postpone its annotations."""
    namespace: dict[str, Any] = {"__name__": "elsewhere", "functools": functools, **names}
    exec(compile(source, "<elsewhere>", "exec", dont_inherit=True), namespace)
    return namespace


_PLAIN_WRAPPER = """
def decorate(method):
    @functools.wraps(method)
    def wrapper(*args, **kwargs):
        return method(*args, **kwargs)
    return wrapper
"""


def _rehinted(method: Callable[..., Any], hint: Any) -> Callable[..., Any]:
    """A wrapper that states its own return hint over ``method``'s."""

    @functools.wraps(method)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return method(*args, **kwargs)

    wrapper.__annotations__ = {"return": hint}
    return wrapper


def _declared_in_its_module(self: Any, obj: Any) -> list[Money]:
    raise AssertionError("A description calls no method.")


def test_a_wrapper_s_own_return_hint_is_the_field_s_type() -> None:
    decorate = _elsewhere(_PLAIN_WRAPPER)["decorate"]

    assert _schema(_rehinted(_hinted(int), str)) == {"type": "string"}
    # Under a plain wrapper, and over a method that states none.
    assert _schema(decorate(_rehinted(_hinted(int), str))) == {"type": "string"}
    assert _schema(_rehinted(lambda self, obj: 1, int)) == {"type": "integer"}


def test_a_wrapper_s_own_return_hint_is_read_in_the_wrapper_s_module() -> None:
    there = _elsewhere("def get_total(self, obj) -> int: ...")["get_total"]

    assert _schema(_rehinted(there, "Money")) == _schema(_hinted(Money))


@pytest.mark.parametrize(
    "method",
    [
        _declared_in_its_module,
        _elsewhere('def get_total(self, obj) -> list["Money"]: ...', Money=Money)["get_total"],
    ],
    ids=["postponed", "evaluated"],
)
def test_a_plain_wrapper_s_hint_is_read_in_the_wrapped_method_s_module(
    method: Callable[..., Any],
) -> None:
    decorate = _elsewhere(_PLAIN_WRAPPER)["decorate"]

    assert _schema(decorate(decorate(method))) == _schema(_hinted(list[Money]))


def test_a_wrapper_that_copies_and_states_no_hint_is_read_as_the_method_it_wraps() -> None:
    bare = functools.update_wrapper(lambda self, obj: 1, _hinted(int), assigned=())

    assert _schema(bare) == {"type": "integer"}


class _Unreadable:
    def __repr__(self) -> str:
        return "unreadable"


@pytest.mark.parametrize(
    "hint",
    [
        "NotImportable",
        "not an expression",
        "list[NotImportable]",
        None,
        Any,
        object,
        int | str,
        Point,
        get_user_model(),
        typing.TypeVar("T"),
        _Unreadable(),
    ],
    ids=str,
)
def test_a_hint_that_cannot_be_read_states_no_type(hint: Any) -> None:
    assert _schema(_hinted(hint)) == {}


def test_a_method_with_no_hint_or_no_method_states_no_type() -> None:
    assert _schema(lambda self, obj: 1) == {}
    assert _schema(None) == {}


def test_a_hinted_value_is_typed_by_no_rule() -> None:
    # The rule says what an ``IntegerField`` renders, and no field renders this value.
    assert _schema(_hinted(int), json_schema_registry=STRING_INTEGERS) == {"type": "integer"}
    with override_settings(SERVICE_SPECS_FIELD_SCHEMA_REGISTRY=f"{__name__}.STRING_INTEGERS"):
        assert _schema(_hinted(int)) == {"type": "integer"}
        assert _schema(_hinted(list[int])) == {"type": "array", "items": {"type": "integer"}}


# -- drf-spectacular's override ------------------------------------------------


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        (serializers.IntegerField, {"type": "integer"}),
        (serializers.IntegerField(allow_null=True), {"type": ["integer", "null"]}),
        (
            serializers.ListField(child=serializers.IntegerField()),
            {"type": "array", "items": {"type": "integer"}},
        ),
        (int, {"type": "integer"}),
        (list[int], {"type": "array", "items": {"type": "integer"}}),
        (LinkSerializer, LINK),
        (LinkSerializer(many=True), {"type": "array", "items": LINK}),
        ({"type": "integer"}, {"type": "integer"}),
        ({"type": "integer", "nullable": True}, {"type": ["integer", "null"]}),
        ({"enum": [1, 2], "nullable": True}, {"type": ["integer", "null"], "enum": [1, 2, None]}),
        ({"type": "string", "format": "date"}, {"type": "string", "format": "date"}),
        (
            {"type": "integer", "minimum": 0, "exclusiveMinimum": True, "example": 3, "x-a": 1},
            {"type": "integer", "minimum": 0},
        ),
        (
            {"type": "array", "items": {"$ref": "#/components/schemas/Link"}},
            {"type": "array", "items": {}},
        ),
    ],
    ids=str,
)
def test_an_override_is_the_field_s_type(override: Any, expected: dict[str, Any]) -> None:
    assert _schema(_annotated(override)) == expected


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        ("INT", {"type": "integer"}),
        ("DATETIME", {"type": "string", "format": "date-time"}),
        ("DATE", {"type": "string", "format": "date"}),
        ("UUID", {"type": "string", "format": "uuid"}),
        ("BINARY", {"type": "string"}),
        ("FLOAT", {"type": "number"}),
        ("DECIMAL", {}),
        ("TIME", {"type": "string"}),
        ("DURATION", {"type": "string"}),
        ("BYTE", {"type": "string"}),
        ("OBJECT", {"type": "object"}),
        ("ANY", {}),
        ("NONE", {}),
    ],
)
def test_an_openapi_type_is_the_field_s_type(member: str, expected: dict[str, Any]) -> None:
    types = pytest.importorskip("drf_spectacular.types")

    assert _schema(_annotated(types.OpenApiTypes[member])) == expected


@pytest.mark.parametrize("encoder", [DjangoJSONEncoder, JSONEncoder])
@pytest.mark.parametrize("value", [decimal.Decimal("1.50"), 1.5], ids=repr)
def test_a_decimal_member_takes_what_a_decimal_or_a_float_is_sent_as(
    value: Any, encoder: type[json.JSONEncoder]
) -> None:
    types = pytest.importorskip("drf_spectacular.types")
    sent = json.loads(json.dumps(value, cls=encoder))

    jsonschema.validate(sent, _schema(_annotated(types.OpenApiTypes.DECIMAL)))


@pytest.mark.parametrize(
    "override",
    [
        {"$ref": "#/components/schemas/Link"},
        {"oneOf": [{"type": "integer"}, {"type": "string"}]},
        serializers.ChoiceField,
        serializers.SerializerMethodField,
        serializers.JSONField,
        serializers.BaseSerializer,
        "NotImportable",
    ],
    ids=str,
)
def test_an_override_that_cannot_be_read_states_no_type(override: Any) -> None:
    assert _schema(_annotated(override)) == {}


def test_an_override_wins_over_the_hint_and_an_empty_one_leaves_it() -> None:
    assert _schema(_annotated(serializers.CharField, hint=int)) == {"type": "string"}
    # As the document reads it.
    assert _schema(_annotated({}, hint=int)) == {"type": "integer"}


def test_an_override_serializer_reads_the_context_of_the_one_it_is_under() -> None:
    class _Asking(serializers.Serializer):
        def get_fields(self) -> dict[str, serializers.Field]:
            assert self.context["request"] is None
            return {"id": serializers.IntegerField()}

    shared = _Asking()

    assert _schema(_annotated(_Asking))["properties"] == {"id": {"type": "integer"}}
    assert _schema(_annotated(shared))["properties"] == {"id": {"type": "integer"}}
    assert shared.parent is None


def test_an_override_serializer_that_cannot_be_described_states_no_type() -> None:
    class _Broken(serializers.Serializer):
        def get_fields(self) -> dict[str, serializers.Field]:
            raise RuntimeError("Not outside a request.")

    assert _schema(_annotated(_Broken)) == {}


@pytest.mark.parametrize(
    "method",
    [
        _hinted(Secret),
        functools.partial(_annotated, BareMarkedSerializer),
        functools.partial(_annotated, BareMarkedSerializer(many=True)),
    ],
    ids=["hint", "override", "override-many"],
)
def test_a_bare_marking_an_annotation_reaches_is_refused(method: Any) -> None:
    if isinstance(method, functools.partial):
        method = method()

    with pytest.raises(ImproperlyConfigured, match="value here is silently ignored"):
        SerializerPresenter(_serializer(method)).output()


def test_another_refusal_while_an_annotation_is_read_states_no_type() -> None:
    class _Misconfigured(serializers.Serializer):
        def get_fields(self) -> dict[str, serializers.Field]:
            raise ImproperlyConfigured("Not this package's marking.")

    assert _schema(_annotated(_Misconfigured)) == {}


def test_an_override_serializer_s_markings_are_read() -> None:
    nested = _field(_annotated(LinkSerializer)).fields

    assert nested is not None
    assert nested.get("token") == OutputField("token", "string", marking=FieldMarking.hidden())


def test_an_agent_is_not_sent_what_an_override_serializer_hides() -> None:
    projection = audience_projection_for_spec(_spec(_annotated(LinkSerializer)))

    sent = project_payload({"total": {"href": "/1/", "token": "secret"}}, projection)

    assert sent == {"total": {"href": "/1/"}}


def test_an_override_naming_its_own_serializer_ends_in_an_open_object() -> None:
    lazy = pytest.importorskip("drf_spectacular.helpers").lazy_serializer
    schema = output_schema(SerializerPresenter(_tree(lazy)).output())

    depth = 0
    while "properties" in schema:
        depth, schema = depth + 1, schema["properties"]["child"]
    assert (depth, schema) == (4, {"type": "object"})


def _tree(lazy: Callable[[str], Any]) -> type[serializers.Serializer]:
    Tree.get_child = _annotated(lazy(f"{__name__}.Tree")())
    return Tree


class Tree(serializers.Serializer):
    child = serializers.SerializerMethodField()


# -- Beside the annotation -----------------------------------------------------


def test_a_registry_s_rule_wins_over_the_annotation() -> None:
    rules = JsonSchemaRegistry(fields=((serializers.SerializerMethodField, {"type": "boolean"}),))

    assert _schema(_hinted(int), json_schema_registry=rules) == {"type": "boolean"}
    assert _schema(_annotated(serializers.IntegerField), json_schema_registry=rules) == {
        "type": "boolean"
    }


def test_a_rule_types_the_field_an_override_names() -> None:
    rules = JsonSchemaRegistry(fields=((CodeField, {"type": "string"}),))

    assert _schema(_annotated(CodeField), json_schema_registry=rules) == {"type": "string"}


def test_the_field_keeps_its_own_label_marking_and_presence() -> None:
    method = _annotated({"type": "integer", "title": "Cents"})
    marking = FieldMarking.handle()

    (own,) = SerializerPresenter(
        _serializer(method, label="Total due", style={MARKING: marking}, allow_null=True)
    ).output()

    assert own == OutputField("total", "integer", nullable=True, label="Total due", marking=marking)
    assert _field(method) == OutputField("total", "integer", label="Cents", always_present=False)


def test_the_type_reaches_a_spec_s_output_schema() -> None:
    schema = spec_output_schema(_spec(_hinted(int)))

    assert schema is not None
    assert "'total': {'type': 'integer'}" in str(schema)


def test_a_hint_is_read_where_drf_spectacular_is_not_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in [name for name in sys.modules if name.split(".")[0] == "drf_spectacular"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "drf_spectacular", None)

    assert _schema(_hinted(int)) == {"type": "integer"}
