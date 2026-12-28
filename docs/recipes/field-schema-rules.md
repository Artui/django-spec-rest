# Field schema rules

A serializer field the seats have no row for, or one whose row says the wrong
thing, is declared by a rule: a field class and the JSON Schema fragment a field
of it is. The rules live in the kernel's
[`JsonSchemaRegistry`][django_service_specs.types.json_schema_registry.JsonSchemaRegistry],
which `django_spec_rest.types.json_schema_registry` re-exports unchanged, and
`SerializerValidator` and `SerializerPresenter` read them before their own table.

Here is a field that keeps a string, such as `AB-12`, while inheriting from
`IntegerField`. By its class it is an `integer`, so the kernel's shape check
answers a JSON body's `"AB-12"` with `400 {"code": ["Expected an integer."]}`
before the serializer sees it:

```python
from rest_framework import serializers


class LooseIntField(serializers.IntegerField):
    def to_internal_value(self, data):
        return data
```

## The project's rules

A rule for a field the project owns belongs to the project, not to each seat.
The kernel's `SERVICE_SPECS_FIELD_SCHEMA_REGISTRY` setting names the project's
registry by dotted path:

```python
# myproject/field_schemas.py
from django_service_specs import JsonSchemaRegistry

FIELD_SCHEMAS = JsonSchemaRegistry().extend(
    fields=[(LooseIntField, {"type": "string"})],
)
```

```python
# settings.py
SERVICE_SPECS_FIELD_SCHEMA_REGISTRY = "myproject.field_schemas.FIELD_SCHEMAS"
```

Every `SerializerValidator` and `SerializerPresenter` then declares a
`LooseIntField` a `string`, at any depth: a nested serializer's field, a
`many=True` row's, a `ListField`'s element. The body's `"AB-12"` reaches the
serializer, and the parameters and the output say `string`. The kernel's
`FormValidator` reads the same setting, so one rule serves a form and a
serializer.

The setting is read whenever a seat declares its fields, never cached, so
`override_settings` reaches a spec built and dispatched before it.

## A seat's own rules, and which rule wins

A seat still takes `json_schema_registry=`, for a rule only it needs:

```python
from django_spec_rest.types.json_schema_registry import DEFAULT_JSON_SCHEMA_REGISTRY

money = DEFAULT_JSON_SCHEMA_REGISTRY.extend(fields=[(MoneyField, {"type": "string"})])
SerializerValidator(InvoiceIn, json_schema_registry=money)
```

The rules of both registries are matched through the field class's MRO:

- **The most specific class wins**, whichever registry holds its rule. A
  project rule for `LooseIntField` beats a seat rule for `IntegerField`, and a
  seat rule for `LooseIntField` beats a project rule for `IntegerField`.
- **For one class, the seat's rule wins** over the project's.
- **Within one registry, two rules for one class are answered by the first**,
  so a rule `extend()` prepends wins. A rule for a base listed before one for
  its subclass no longer answers the subclass: the subclass's own rule does.
- **An empty seat registry adds nothing** and still reads the project's.

`project_registry=False` opts one seat out of the project's rules; its own
`json_schema_registry=` still applies:

```python
SerializerPresenter(LegacyOut, project_registry=False)
```

The variant of a spec one request dispatches (a `PATCH`'s partial copy, a form
body's lenient one) keeps the seat's registry and its opt-out.

## A method field needs no rule when its method says its type

A `SerializerMethodField` has no type of its own. Where no rule names its class,
`SerializerPresenter` reads the method's annotation, so a tool's `outputSchema`
says what the OpenAPI document says:

```python
from drf_spectacular.utils import extend_schema_field


class InvoiceOut(serializers.Serializer):
    total = serializers.SerializerMethodField()
    paid = serializers.SerializerMethodField()
    link = serializers.SerializerMethodField()

    def get_total(self, invoice) -> int | None: ...

    @extend_schema_field(serializers.BooleanField)
    def get_paid(self, invoice): ...

    @extend_schema_field({"type": "string", "maxLength": 200})
    def get_link(self, invoice): ...
```

- **`@extend_schema_field` wins over the return hint.** It may name a field or
  a serializer, whose nested fields and markings are read too, an
  `OpenApiTypes` member, a Python type or a raw schema. The hint is read with
  or without drf-spectacular installed. A decorator's wrapper is read by its own
  hint only where one is set after `functools.wraps`, which replaces the
  wrapper's annotations with the wrapped method's; otherwise the method's hint
  is the one read.
- **A return hint is read as a dataclass field's is**: a scalar, a `Literal`, an
  `Enum`, a dataclass, a `dict`, a `list` of any of these, and any of them or
  `None`. A tuple typed by position, such as `tuple[int, str]`, states no
  element type, at any depth.
- **Two `OpenApiTypes` members state less than drf-spectacular maps them to**,
  to match what is sent: `DECIMAL` states no type, since a `Decimal` may leave
  as a string and a float leaves as a number, and `DURATION` is a `string` with
  no format.
- **A raw schema keeps what JSON Schema spells the same**, and `nullable`. The
  rest is left out: a `$ref`, which names a component of the document, a
  `oneOf`, an `example`.
- **An annotation that cannot be read states no type**, as no annotation does,
  and does not raise: a name that cannot be imported at run time, a union of two
  types, a `NamedTuple`. A marking written bare (`style={MARKING: "hidden"}`) on
  a serializer the annotation reaches is no such case: it raises
  `ImproperlyConfigured`, as it does anywhere else, rather than send the value.
- **A rule wins**, whether it names `SerializerMethodField` or a subclass of it.
  Write one for a subclass whose `to_representation` changes what the method
  returned, which its annotation does not say. A rule also types the field class
  `@extend_schema_field` names, and never a value that only a hint describes.

The annotation is a claim, not a check: nothing compares it with what the
method returns. A method annotated `-> int` that returns `"12"` advertises an
`integer`, and a client that validates against `outputSchema` may refuse the
result.

## What a rule can state

A fragment becomes the field's `Parameter` or `OutputField` through the kernel's
[`fragment_keywords`][django_service_specs.schema.fragment_keywords.fragment_keywords]:
`type`, `format` and `enum` where the kernel can state them, a parameter's bounds,
and any other keyword as advertised-only `json_schema_extra`. The field's own
`required`, `allow_null`, `help_text` and `label` stand beside the fragment.

## The OpenAPI document

With the `[openapi]` extra and
[`enable_openapi()`][django_spec_rest.openapi.enable_openapi.enable_openapi], the
document follows the same rules. `ServiceAutoSchema` asks the same lookup for
every field it maps, the seat's rules in front of the project's, so a
`LooseIntField` ruled a `string` is a `string` in the request and the response
components as well as in the compiled spec, at every depth: a nested
serializer's field, a `many=True` row's, a `ListField`'s element, a listed
selector's rows. `project_registry=False` opts the seat's components out too,
and a serializer no seat documents, such as a spec-less action's
`serializer_class`, reads the project's rules alone.

What the document states:

- **The fragment as written**, keywords the kernel drops included, so
  `{"type": "string", "format": "money"}` is a string of format `money` in the
  document.
- **The field's own meta beside it**: `readOnly`, `nullable` and the
  `help_text` as `description`, which wins over a description in the rule. A
  `["string", "null"]` type is `nullable: true` under OpenAPI 3.0 and keeps a
  single `"null"` under 3.1.
- **No `$ref` the document cannot resolve.** A `$ref` (and any `$defs`) in a
  rule names a schema the document has no component for, so it is dropped and
  drf-spectacular warns, naming the field class, the reference and the field.
- **The rule over drf-spectacular's own answer**: a field class a rule types is
  documented by the rule even where `@extend_schema_field` or an
  `OpenApiSerializerFieldExtension` annotates it. A field no rule types keeps
  drf-spectacular's mapping.

One serializer is one component. Where two seats with different rules
document the same serializer class, the component carries the rules of the
first operation that maps it; give the second seat its own serializer
subclass to document both.
