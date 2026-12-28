from __future__ import annotations

import copy
import dataclasses
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from types import MappingProxyType
from typing import Any, Final

from django.core.exceptions import ImproperlyConfigured
from django_service_specs.output.field_marking import FieldMarking
from django_service_specs.output.output import Output, OutputField
from django_service_specs.output.presentation_context import PresentationContext
from django_service_specs.output.presenter import Presenter
from django_service_specs.parameters.invalid_arguments import (
    InvalidArguments as KernelInvalidArguments,
)
from django_service_specs.parameters.non_field_errors import NON_FIELD_ERRORS
from django_service_specs.schema.fragment_keywords import fragment_keywords
from rest_framework import serializers
from rest_framework.fields import empty as _drf_empty

from django_spec_rest.service_specs.base_serializer_context import base_serializer_context
from django_spec_rest.service_specs.drf_invalid_arguments import DRFInvalidArguments
from django_spec_rest.service_specs.method_annotation import method_annotation
from django_spec_rest.service_specs.renderable_serializer_class import (
    renderable_serializer_class,
)
from django_spec_rest.service_specs.utils import (
    MAX_SERIALIZER_APPEARANCES,
    hinted_field,
    output_view_layers,
    registered_fragment,
    serializer_context,
    shared_json_type,
    untype_positions,
    writes_iso_duration,
)
from django_spec_rest.types.field_marking import MARKING
from django_spec_rest.types.json_schema_registry import JsonSchemaRegistry

# The kernel's JSON type and format per DRF field class, first ``isinstance``
# hit wins, so a subclass precedes its base. A format the kernel does not name
# (``time``, ``uuid``, ``email``, ``uri``) is left out: those fields still
# render a string, and a format a kernel reader cannot act on
# is left off rather than refused.
_SCALARS: Final[tuple[tuple[type[serializers.Field], str, str | None], ...]] = (
    (serializers.BooleanField, "boolean", None),
    (serializers.IntegerField, "integer", None),
    (serializers.FloatField, "number", None),
    (serializers.DecimalField, "string", "decimal"),
    (serializers.DateTimeField, "string", "date-time"),
    (serializers.DateField, "string", "date"),
    (serializers.TimeField, "string", None),
    (serializers.UUIDField, "string", None),
    (serializers.CharField, "string", None),
    (serializers.DictField, "object", None),
)


@dataclasses.dataclass(frozen=True)
class _Shape:
    """What one DRF field declares, before it is named: the half ``OutputField`` shares."""

    type: str | None
    format: str | None = None
    fields: Output | None = None
    items: str | Output | None = None
    items_nullable: bool = False
    choices: tuple[tuple[Any, str], ...] | None = None


class _BareMarking(ImproperlyConfigured):
    """A marking the author wrote bare: the one refusal reading an annotation lets through."""


class SerializerPresenter(Presenter):
    """An operation's output declared as a DRF serializer, rendered through it.

    ``output()`` reads the serializer's fields into the kernel's
    [`Output`][django_service_specs.output.output.Output], in declaration order:

    - A ``write_only`` field is never rendered, so it is not declared.
    - **Type**: JSON's own, with ``decimal``, ``date-time`` and ``date`` as
      formats. A nested serializer is an object carrying its own ``Output``; a
      ``many=True`` serializer, and a ``ListField`` whose child is one, is an
      array of that ``Output``; a ``MultipleChoiceField`` is an array of its
      choices. A ``SerializerMethodField`` is what its method is annotated to
      return: the type drf-spectacular's ``@extend_schema_field`` names, else
      the return hint. A field DRF gives no type, a ``JSONField`` or a method
      with no annotation that can be read say, is declared ``any``, so a
      schema describes it with no ``type`` rather than as a string it may not
      be.
    - **Label**: the author's, when one was written. DRF derives ``Vat id`` from
      ``vat_id`` when none was, and that is ``None`` here: a derived label
      says nothing the name does not.
    - **Choices**: every ``(value, display)`` pair a ``ChoiceField`` holds,
      typed by the values when they share a type.
    - **Presence**: ``always_present`` is true where DRF is bound to emit the
      key: a required field, one with a default, and one allowing ``null``. A
      read-only field with neither is dropped when DRF cannot read it.
      Under ``shaped=True``, no field at any depth is: the spec compiles a
      shape, an argument such as a ``fields`` selector that the serializer
      reads off the request, and a key is always present only if it is
      present under every value the caller may send. Such an argument
      declares no choices, so the values are any string, and which keys
      each one drops is the serializer's to decide when it renders, so the
      keys present under all of them are none that can be named. The
      default, ``False``, is the presence above.
    - **Marking**: the ``FieldMarking`` found in the field's ``style``, under
      ``MARKING`` or any other key, and a value under ``MARKING`` that is not
      one refused. Nested outputs carry their own.

    ``field_audiences`` is the spec's own output declaration, a field name to a
    ``FieldMarking``, layered over the serializer's markings **at the top level
    only**. The layered marking is the
    compiled ``OutputField.marking``, which is the seat
    [`audience_projection_for_spec`][django_service_specs.dispatch.audience_projection_for_spec.audience_projection_for_spec]
    reads, so every engine projects the one declaration with no ``overrides=``,
    which stays a mount's. A name that is no output field is refused when the
    output is read: a hidden marking that silently applies to nothing is a field
    shown to an agent.

    ``presented(value, context)`` is what the kernel's ``present`` asks for:
    the serializer's ``.data`` for one value, under the serializer context
    derived from the call's ``PresentationContext``. The ``request`` and
    ``view`` the call registered as pool seeds, read from ``ambient``, are the
    serializer's own, and where a seed is absent or ``None``, the entry of
    that name in ``call_context``; a call that carries neither gets an
    offline request whose ``user`` is the principal, so a
    ``SerializerMethodField`` reading ``self.context["request"].user``
    renders for the principal the call ran for, and whose query string is
    the call's ``shapes``, so a serializer reading a ``fields`` selector off
    ``request.query_params`` finds the one the caller sent. A request the
    call carries is left as it is.
    Over that, the output half of the view hooks a DRF edge adds to the
    result's context (``output_view_layers``), resolved with the value, then
    this Presenter's own ``serializer_context``, each winning on a key it shares
    with what it layers over (see
    ``serializer_context`` in ``service_specs/utils.py``).
    The callable declares what it reads from the call's pool, ``request``,
    ``view``, ``user`` or a registered seed, and the value being presented
    under ``value_keyword``: ``result`` for a service's output, ``instance``
    for a retrieve, nothing where it is ``None``.

    ``presented_rows(values, context)`` is what the kernel's ``present`` asks
    for a list: a page's rows over HTTP, a ``many`` service's return. **The
    callable is asked once for them all**, offered the rows under ``page``,
    the name drfs gave a list's, and under ``value_keyword`` too where it
    names one, so a ``many`` service's ``result`` is its whole return, as the
    view's output hook is handed it. A lookup it batches over the rows runs
    once a page, not once a row. The rows are a list, already evaluated:
    not a queryset to filter further, nor DRF's ``Page``. They render as one
    ``many=True`` serializer, so a ``Meta.list_serializer_class`` and its
    ``to_representation`` run as behind a DRF view, and its answer must keep
    one row per value, in order, which the kernel checks: it adds affordances
    to each row by its position. A ``None`` row stays ``None`` in its place,
    as ``presented`` answers it, and the serializer renders the others.

    ``present(value)`` is the context-free form, and delegates to
    ``presented(value, None)``: a ``None`` context is the serializer context
    a serializer is described with outside any call (``request``, ``view``
    and ``format`` present, each ``None``), so a ``get_fields`` reading
    ``self.context["request"]`` neither raises there nor sees a principal. It
    is what a ``DispatchResult`` a transport built by hand is presented with,
    and with no call to resolve it against, ``serializer_context`` is not
    asked (test_present_with_no_call_runs_no_callable).

    A dataclass type is read and rendered through a ``DataclassSerializer``
    built for it, and a ``BaseSerializer`` that is not a ``Serializer``
    declares no fields, so its output is empty while it still presents.

    **A field's type can be a rule's.** Before its own table, a field's class
    is asked of the kernel's
    [`registered_fragment`][django_service_specs.schema.registered_fragment.registered_fragment]:
    the most specific class in its MRO with a rule in ``json_schema_registry``
    or in the project's, which ``SERVICE_SPECS_FIELD_SCHEMA_REGISTRY`` names
    unless ``project_registry=False``, the seat's answering a class both name.
    The setting is read on every declaration, so ``override_settings`` reaches
    a seat built before it (see [field schema rules](../recipes/field-schema-rules.md)).
    """

    def __init__(
        self,
        serializer_class: type,
        *,
        field_audiences: Mapping[str, FieldMarking] | None = None,
        serializer_context: Callable[..., Mapping[str, Any]] | None = None,
        value_keyword: str | None = "result",
        shaped: bool = False,
        json_schema_registry: JsonSchemaRegistry | None = None,
        project_registry: bool = True,
    ) -> None:
        # Resolved, not instantiated: specs load at import, and fields need the app registry.
        if not isinstance(serializer_class, type):
            raise ImproperlyConfigured(_REFUSED.format(declared=serializer_class))
        resolved = renderable_serializer_class(serializer_class)
        if not issubclass(resolved, serializers.BaseSerializer):
            raise ImproperlyConfigured(_REFUSED.format(declared=serializer_class))
        for name, marking in (field_audiences or {}).items():
            if not isinstance(marking, FieldMarking):
                raise ImproperlyConfigured(
                    f"SerializerPresenter: field_audiences[{name!r}] is {marking!r}, not a "
                    "FieldMarking. Use FieldMarking.handle() / .hidden() / .label()."
                )
        self.serializer_class = resolved
        self.field_audiences: Mapping[str, FieldMarking] = MappingProxyType(
            dict(field_audiences or {})
        )
        self.serializer_context = serializer_context
        self.value_keyword = value_keyword
        self.shaped = shaped
        self.json_schema_registry = json_schema_registry
        self.project_registry = project_registry

    def output(self) -> Output:
        """The serializer's fields as an Output, with ``field_audiences`` layered on."""
        serializer = self.serializer_class(context=_context())
        output = (
            _output(
                serializer,
                path=(),
                registry=self.json_schema_registry,
                project_registry=self.project_registry,
            )
            if isinstance(serializer, serializers.Serializer)
            else Output()
        )
        if self.shaped:
            output = _none_always_present(output)
        unknown = sorted(set(self.field_audiences) - set(output.names()))
        if unknown:
            raise ImproperlyConfigured(
                f"{self.serializer_class.__name__}: field_audiences names {unknown!r}, which "
                f"the serializer does not output. It outputs {list(output.names())!r}."
            )
        return Output(
            tuple(
                dataclasses.replace(field, marking=self.field_audiences[field.name])
                if field.name in self.field_audiences
                else field
                for field in output
            )
        )

    def present(self, value: Any) -> Any:
        """One value as the serializer's ``.data``, with no call to render for."""
        return self.presented(value, None)

    def presented(self, value: Any, context: PresentationContext | None) -> Any:
        """One value as the serializer's ``.data``, under the context of the call it belongs to.

        ``None`` is presented as ``None``: it is JSON's null, and a serializer
        handed none renders a row of blank fields indistinguishable from a real one.

        A serializer refusing to render, DRF's ``ValidationError``, leaves as
        the dual-base
        [`DRFInvalidArguments`][django_spec_rest.service_specs.drf_invalid_arguments.DRFInvalidArguments],
        raised from it, so a route over the kernel's ``present`` reads the
        kernel's refusal of the arguments, a read-shaping ``fields`` naming no
        field among them. A mapping detail is kept as it is, and a list, which
        is all DRF makes of a message, goes under the kernel's
        ``NON_FIELD_ERRORS``; every message keeps its code. One that is
        already the kernel's ``InvalidArguments`` leaves as raised. A view
        presents through the kernel's ``present``, so the refusal reaches HTTP
        as a ``400`` whose body is the mapping
        (``tests/service_specs/test_a_presenter_s_refusal.py``).
        """
        if value is None:
            return None
        with _refusals_as_the_kernel_s():
            return self.serializer_class(
                value, context=self._context(value, context, extras=self._named(value))
            ).data

    def presented_rows(
        self, values: Sequence[Any], context: PresentationContext | None
    ) -> list[Any]:
        """A list's rows as one ``many=True`` render, its context asked for once.

        A ``None`` row is presented as ``None`` in its place, and the
        serializer renders the rest. A ``list_serializer_class`` answering
        another count for them is refused here when a ``None`` is to be
        placed among its answer; otherwise the kernel refuses it, comparing
        the answer with the rows it handed over
        (test_a_list_serializer_answering_another_count_beside_a_none_is_refused).

        A serializer's refusal leaves as ``presented``'s does
        (test_a_refusal_on_a_page_leaves_as_the_kernel_s).
        """
        rows = [value for value in values if value is not None]
        with _refusals_as_the_kernel_s():
            rendered = list(
                self.serializer_class(
                    rows,
                    many=True,
                    context=self._context(
                        rows, context, extras={**self._named(rows), "page": rows}
                    ),
                ).data
            )
        if len(rows) == len(values):
            return rendered
        if len(rendered) != len(rows):
            raise ImproperlyConfigured(
                f"{self.serializer_class.__name__}: its list serializer answered {len(rendered)} "
                f"rows for {len(rows)} rows. Answer one row per value, in the order given."
            )
        answers = iter(rendered)
        return [None if value is None else next(answers) for value in values]

    def _named(self, value: Any) -> dict[str, Any]:
        """``value`` under ``value_keyword``, or nothing where the presenter names none."""
        return {} if self.value_keyword is None else {self.value_keyword: value}

    def _context(
        self, value: Any, context: PresentationContext | None, *, extras: Mapping[str, Any]
    ) -> dict[str, Any]:
        """The serializer context for ``value``, one row or a list's rows, in ``context``'s call."""
        if context is None:
            return _context()
        return serializer_context(
            context.principal,
            context.ambient,
            None,
            view_layers=output_view_layers(
                context.ambient, value if self.value_keyword is not None else None
            ),
            provider=self.serializer_context,
            extras=extras,
            call_context=context.call_context,
            shapes=context.shapes,
        )


_REFUSED: Final = (
    "SerializerPresenter takes a serializer class or a dataclass type; got {declared!r}."
)


@contextmanager
def _refusals_as_the_kernel_s() -> Generator[None]:
    """A serializer's ``ValidationError`` raised as the dual ``DRFInvalidArguments``."""
    try:
        yield
    except KernelInvalidArguments:
        raise
    except serializers.ValidationError as exc:
        detail = exc.detail
        raise DRFInvalidArguments(
            detail if isinstance(detail, Mapping) else {NON_FIELD_ERRORS: detail}
        ) from exc


def _context() -> dict[str, Any]:
    """The description context: DRF's three keys, each ``None``, for no call."""
    return base_serializer_context(view=None, request=None)


def _output(
    serializer: serializers.Serializer,
    *,
    path: tuple[type, ...],
    registry: JsonSchemaRegistry | None,
    project_registry: bool,
) -> Output:
    path = (*path, type(serializer))
    return Output(
        tuple(
            _output_field(
                name,
                field,
                serializer=serializer,
                path=path,
                registry=registry,
                project_registry=project_registry,
            )
            for name, field in serializer.fields.items()
            if not field.write_only
        )
    )


def _output_field(
    name: str,
    field: serializers.Field,
    *,
    serializer: serializers.Serializer,
    path: tuple[type, ...],
    registry: JsonSchemaRegistry | None,
    project_registry: bool,
) -> OutputField:
    """One rendered field as an ``OutputField``."""
    if serializers.SerializerMethodField in path:
        untype_positions(field, serializer=serializer)
    declared = _declared(field, path=path, registry=registry, project_registry=project_registry)
    label = declared.pop("label", None)
    return OutputField(
        name,
        declared.pop("type"),
        label=_declared_label(name, field) or label,
        always_present=_always_rendered(field),
        marking=_marking(field, serializer=serializer, name=name),
        **declared,
    )


def _declared(
    field: serializers.Field,
    *,
    path: tuple[type, ...],
    registry: JsonSchemaRegistry | None,
    project_registry: bool,
) -> dict[str, Any]:
    """The keywords of an ``OutputField`` that say what ``field`` holds: a rule's, else its own."""
    fragment = registered_fragment(field, registry, project_registry=project_registry)
    declared: dict[str, Any] | None = None
    if fragment is not None:
        declared = fragment_keywords(fragment, output=True)
    elif isinstance(field, serializers.SerializerMethodField):
        declared = _annotated(
            field, path=path, registry=registry, project_registry=project_registry
        )
    if declared is None:
        shape = _shape(field, path=path, registry=registry, project_registry=project_registry)
        declared = {
            "type": shape.type or "any",
            "format": shape.format,
            "choices": shape.choices,
            "fields": shape.fields,
            "items": shape.items,
            "items_nullable": shape.items_nullable,
        }
    declared["nullable"] = field.allow_null or declared.get("nullable", False)
    return declared


def _annotated(
    field: serializers.SerializerMethodField,
    *,
    path: tuple[type, ...],
    registry: JsonSchemaRegistry | None,
    project_registry: bool,
) -> dict[str, Any] | None:
    """What ``field``'s method is annotated to return, or ``None``: reading it runs project code."""
    path = (*path, serializers.SerializerMethodField)
    try:
        annotation = method_annotation(getattr(field.parent, field.method_name))
        if isinstance(annotation, dict):
            return annotation
        if isinstance(annotation, type) and issubclass(annotation, serializers.Field):
            annotation = annotation()
        if isinstance(annotation, serializers.Field):
            annotation = copy.deepcopy(annotation)
            annotation.parent = field.parent
            return _declared(
                annotation, path=path, registry=registry, project_registry=project_registry
            )
        return _declared(hinted_field(annotation), path=path, registry=None, project_registry=False)
    except _BareMarking:
        raise
    except Exception:
        return None


def _none_always_present(output: Output) -> Output:
    """``output`` with no field at any depth ``always_present``: a shaped spec's output."""
    return Output(
        tuple(
            dataclasses.replace(
                field,
                always_present=False,
                fields=None if field.fields is None else _none_always_present(field.fields),
                items=(
                    _none_always_present(field.items)
                    if isinstance(field.items, Output)
                    else field.items
                ),
            )
            for field in output
        )
    )


def _shape(
    field: serializers.Field,
    *,
    path: tuple[type, ...],
    registry: JsonSchemaRegistry | None,
    project_registry: bool,
) -> _Shape:
    """One field's type, and what it nests, with ``type=None`` where DRF names none."""
    if isinstance(field, serializers.ListSerializer | serializers.ListField):
        child: Any = field.child
        fragment = (
            registered_fragment(child, registry, project_registry=project_registry)
            if isinstance(field, serializers.ListField)
            else None
        )
        if fragment is not None:
            kind = fragment_keywords(fragment, output=True)["type"]
            return _Shape("array", items=None if kind == "any" else kind)
        element = _shape(child, path=path, registry=registry, project_registry=project_registry)
        items = element.fields if element.fields is not None else element.type
        return _Shape("array", items=items, items_nullable=items is not None and child.allow_null)
    if isinstance(field, serializers.ManyRelatedField):
        return _Shape("array")
    if isinstance(field, serializers.Serializer):
        if path.count(type(field)) >= MAX_SERIALIZER_APPEARANCES:
            return _Shape("object")
        return _Shape(
            "object",
            fields=_output(field, path=path, registry=registry, project_registry=project_registry),
        )
    if isinstance(field, serializers.MultipleChoiceField):
        choices = _choices(field)
        return _Shape("array", items=_choices_type(choices), choices=choices)
    if isinstance(field, serializers.ChoiceField):
        choices = _choices(field)
        json_type = _choices_type(choices)
        return _Shape(json_type, choices=choices if json_type else None)
    if isinstance(field, serializers.DurationField):
        return _Shape("string", format="duration" if writes_iso_duration(field) else None)
    for cls, json_type, fmt in _SCALARS:
        if isinstance(field, cls):
            return _Shape(json_type, format=fmt)
    return _Shape(None)


def _choices(field: serializers.ChoiceField) -> tuple[tuple[Any, str], ...]:
    # ``str()`` for a lazy translation, read in the language active when the output is read.
    return tuple((value, str(display)) for value, display in field.choices.items())


def _choices_type(choices: tuple[tuple[Any, str], ...]) -> str | None:
    """The JSON type every non-null choice value shares, or ``None`` when they share none."""
    return shared_json_type(value for value, _ in choices if value is not None)


def _declared_label(name: str, field: serializers.Field) -> str | None:
    """The field's ``label`` when its author wrote one, else ``None``."""
    label = str(field.label)
    return None if label == name.replace("_", " ").capitalize() else label


def _always_rendered(field: serializers.Field) -> bool:
    """Whether DRF is bound to emit this field's key."""
    return bool(field.required or field.default is not _drf_empty or field.allow_null)


def _marking(
    field: serializers.Field, *, serializer: serializers.Serializer, name: str
) -> FieldMarking | None:
    """The field's ``FieldMarking``, or ``None``."""
    style: dict[Any, Any] = field.style or {}
    if MARKING in style and not isinstance(style[MARKING], FieldMarking):
        raise _BareMarking(
            f"{type(serializer).__name__}.{name}: style[{MARKING!r}] is {style[MARKING]!r}, "
            "not a FieldMarking. Use FieldMarking.handle() / .hidden() / .label(); a bare "
            "value here is silently ignored."
        )
    return next((value for value in style.values() if isinstance(value, FieldMarking)), None)
