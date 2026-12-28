from __future__ import annotations

from typing import Any, cast

from django.core.exceptions import ImproperlyConfigured


def enable_openapi(schema_class: type[Any] | None = None) -> None:
    """Set ``schema_class``, by default
    [`ServiceAutoSchema`][django_spec_rest.openapi.service_auto_schema.ServiceAutoSchema],
    as the schema on every library view class.

    Call once from ``AppConfig.ready()`` (or anywhere after Django apps are
    loaded) to make ``drf-spectacular`` see a spec's request bodies, response
    bodies, success statuses, and 422 contracts, a kernel ``ServiceSpec`` or
    ``SelectorSpec`` read off its Validator and presenter, on:

    - ``ServiceCreateView``, ``ServiceUpdateView``, ``ServiceDeleteView``
    - ``SelectorListView``, ``SelectorRetrieveView``
    - ``ServiceViewSet``, ``SelectorViewSet``
    - ``ServiceCreateMixin``, ``ServiceUpdateMixin``, ``ServiceDestroyMixin``,
      ``SelectorListMixin``, ``SelectorRetrieveMixin``

    The function-local imports keep ``drf-spectacular`` an optional
    dependency: importing
    ``django_spec_rest.openapi`` does not require it, and only
    this call brings in the schema-generator code.

    ``schema_class`` is a project's own subclass of ``ServiceAutoSchema``.
    Anything else is refused with ``ImproperlyConfigured`` before anything is
    set: a class that is no subclass reads no spec, so every library view
    would lose the contract this call is for. The last call wins: each sets
    its class on every library view class, so one with no ``schema_class``
    puts ``ServiceAutoSchema`` back.

    User subclasses inherit that ``schema`` automatically;
    classes that set ``schema = ...`` explicitly keep their own choice. A
    project's ``GenericViewSet`` composed of the mixins inherits it only where
    a mixin comes before ``GenericViewSet`` in its bases, since DRF's
    ``APIView`` carries a ``schema`` of its own
    (test_the_documented_setup's
    test_a_mixin_listed_first_documents_its_spec_with_no_schema_of_its_own).

    Where a mixin does come first, its schema also wins over a project's
    ``DEFAULT_SCHEMA_CLASS``, even a subclass of ``ServiceAutoSchema``: pass
    that subclass as ``schema_class``, or set ``schema = ProjectSchema()`` on
    the one class
    (test_the_documented_setup's
    test_a_mixin_listed_first_overrides_a_project_s_default_schema_class).

    It also inserts
    [`reserved_components_hook`][django_spec_rest.openapi.reserved_components_hook.reserved_components_hook]
    first in drf-spectacular's ``POSTPROCESSING_HOOKS``, before the project's
    own hooks and once however often it is called, so a component of the
    project's under a name the package documents its refusals by is refused
    on any view. It recognises the package's own references by the identity
    of their ``$ref`` strings, so a project hook that rebuilds those strings
    (a JSON round trip) must run after it, not before.
    """
    from drf_spectacular.settings import spectacular_settings

    from django_spec_rest.openapi.reserved_components_hook import (
        reserved_components_hook,
    )
    from django_spec_rest.openapi.service_auto_schema import ServiceAutoSchema
    from django_spec_rest.views.mutation.service_create_view import (
        ServiceCreateView,
    )
    from django_spec_rest.views.mutation.service_delete_view import (
        ServiceDeleteView,
    )
    from django_spec_rest.views.mutation.service_update_view import (
        ServiceUpdateView,
    )
    from django_spec_rest.views.query.selector_list_view import SelectorListView
    from django_spec_rest.views.query.selector_retrieve_view import (
        SelectorRetrieveView,
    )
    from django_spec_rest.viewsets.selector_list_mixin import SelectorListMixin
    from django_spec_rest.viewsets.selector_retrieve_mixin import (
        SelectorRetrieveMixin,
    )
    from django_spec_rest.viewsets.selector_viewset import SelectorViewSet
    from django_spec_rest.viewsets.service_create_mixin import ServiceCreateMixin
    from django_spec_rest.viewsets.service_destroy_mixin import ServiceDestroyMixin
    from django_spec_rest.viewsets.service_update_mixin import ServiceUpdateMixin
    from django_spec_rest.viewsets.service_viewset import ServiceViewSet

    if schema_class is None:
        schema_class = ServiceAutoSchema
    if not isinstance(schema_class, type) or not issubclass(schema_class, ServiceAutoSchema):
        raise ImproperlyConfigured(
            "enable_openapi(schema_class=...) takes a subclass of ServiceAutoSchema; "
            f"got {schema_class!r}."
        )
    classes = cast(
        "tuple[type[Any], ...]",
        (
            ServiceCreateView,
            ServiceUpdateView,
            ServiceDeleteView,
            SelectorListView,
            SelectorRetrieveView,
            ServiceViewSet,
            SelectorViewSet,
            ServiceCreateMixin,
            ServiceUpdateMixin,
            ServiceDestroyMixin,
            SelectorListMixin,
            SelectorRetrieveMixin,
        ),
    )
    for view_cls in classes:
        view_cls.schema = schema_class()
    hooks = spectacular_settings.POSTPROCESSING_HOOKS
    if reserved_components_hook not in hooks:
        hooks.insert(0, reserved_components_hook)
