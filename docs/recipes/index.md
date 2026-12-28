# Recipes

Task-shaped how-tos. Each assumes the [Quickstart](../quickstart.md) and
[Concepts](../concepts.md). What a spec itself declares (preconditions,
affordances, queryset shaping, nested relations, bulk writes, a spec registry
shared by several transports) is the
[kernel's documentation](https://artui.github.io/django-service-specs/).

- **[Viewsets and custom actions](service-action.md)**: `action_specs`,
  `@service_action`, `@selector_action`, and composing a viewset from the
  per-action mixins.
- **[View hooks and providers](extra-kwargs.md)**: the server's values for a
  service, on the spec and on the view, and which outranks which.
- **[DRF permission classes](permissions.md)**: `DRFPermissionCheck` on a spec,
  over HTTP and off it.
- **[Impersonation](impersonation.md)**: `get_principal`, the hook answering whom a
  request runs as, for a support agent logged in as a customer or an agent
  acting for a person.
- **[Filter a selector with `filter_set`](selector-filtering.md)**: a
  `django-filter` `FilterSet` read off the query string.
- **[Serializer context](serializer-context.md)**: one context dict per
  request, and the keys a spec or a view adds.
- **[Calling a spec off HTTP](off-http-inputs.md)**: the kernel's `dispatch`
  over a spec a route serves.
- **[A stand-in view for MCP and agents](offline-view.md)**: `offline_view`, one
  seed that gives DRF permission classes and view-reading providers the
  `view.kwargs` a route would have captured, on django-spec-mcp and
  django-spec-agents alike, and `offline_pair`, which seeds the request with it.
- **[Link affordances to their routes](affordance-links.md)**: `link_routes`,
  and the `href` and `method` each affordance entry gains.
- **[Field schema rules](field-schema-rules.md)**: the project's
  `SERVICE_SPECS_FIELD_SCHEMA_REGISTRY` behind a seat's own registry, and
  which rule wins.
- **[Serving a spec on a spec-html page](one-spec-on-a-page.md)**: one spec on a
  viewset and a `SpecFormView`, what a permission class is handed on the page,
  and a spec that needs no DRF view.
