# django-spec-rest

`django-service-specs` specs (the kernel's) served over Django REST Framework: `views/` holds
the standalone views, `viewsets/` the viewset mixins and action decorators, and `openapi/` the
drf-spectacular schema. DRF fills three seats of a spec: `SerializerValidator`,
`SerializerPresenter` and `DRFPermissionCheck`.

A spec's fields, its typed check, its dispatch and its refusals are the kernel's. Change them
there, not here. This package maps them onto a DRF request and response.

## Commands

- What CI checks, except the version matrix, the lowest declared versions, the run without
  `django.contrib.contenttypes` and the scan of the history for secrets:
  `make lint format-check test examples docs-build && uv run pre-commit run --all-files`
- One test file: `uv run pytest tests/views/test_kernel_edge.py --no-cov`. Without `--no-cov`
  it fails the 100% coverage gate, which counts the whole package.
- `make examples` runs the example project's own suite, which `make test` does not collect.

Style, layering, comment length and the like are checks, in `pyproject.toml` and
`.pre-commit-config.yaml`; their messages say what to do.

## Where code goes

- `service_specs/` is the adapter: it fills the kernel's seats from DRF, and translates the
  kernel's refusals into DRF's and back. `dispatch/` calls it, never the reverse.
- `dispatch/kernel_arguments.py` is the one place a request becomes the kernel's arguments,
  `dispatch/dispatch_kernel_spec.py` the one place the kernel's `dispatch` is called with them,
  and `KERNEL_REFUSALS` in `dispatch/answer_refusal.py` the one map from a refusal to DRF's
  answer. A view does not call the kernel's `dispatch` or build the arguments itself: a write
  goes through `dispatch_mutation_for_spec` in `views/mutation/utils.py`, a read through
  `dispatch_kernel_selector` in `selectors/utils.py`.
- A spec is checked at `as_view()`, before any request: `views/spec_validation/` holds the
  checks, each public one in its own module and the shared ones in `utils.py`, and
  `viewsets/utils.py` runs them over `action_specs` and the decorated actions. The public ones
  stay importable from the package, which `tests/test_old_import_paths.py` holds.
- `types/` holds the value shapes the rest share. When one needs a shape from elsewhere, move
  that shape into `types/` first.
- `tests/test_import_boundaries.py` lists every module outside the transport packages that
  imports DRF, the views or the adapter. A new entry is a decision: write its reason beside it.
- A name exported at the root is in the root's `__all__` and in `_SURFACE` in
  `tests/test_dispatch_surface.py`. A project imports the kernel's names from the kernel:
  `JsonSchemaRegistry` is the exception, since earlier releases exported it.
- A new public symbol gets a line in `CHANGELOG.md` under `[Unreleased]`.
- `service_specs/` exports nothing from its `__init__`: its names are imported from their own
  modules. `dispatch/` has no public name.

## Names

- Views and viewsets follow DRF's generic views, with `Service` for a write and `Selector` for
  a read: `ServiceCreateView`, `SelectorListView`, `ServiceCreateMixin`.
- A seat is named for the DRF object it wraps and the kernel seat it fills.
- A refusal that is both DRF's and the kernel's is prefixed `DRF` and subclasses both, as
  `DRFNotPermitted` does. The kernel's own name always means the kernel's class.

## Decisions that look like mistakes

- **An update or delete spec's row is found by its own target selector, never by
  `get_object()`.** So `filter_backends` do not narrow the row a `PATCH` or `DELETE` reaches:
  tenant scoping belongs in the selector's queryset. The view's object permissions are still
  asked of the row.
- **A JSON body meets the kernel's types first; a form body meets the serializer alone.** The
  edge dispatches a lenient copy of the validator for a form body, and for a JSON one only
  where `lenient_json_body` or `SPEC_REST_LENIENT_JSON_BODY` says so. Otherwise a JSON
  `"true"` is a string, not a boolean.
- **A key the spec does not declare is dropped at the edge**, where the kernel's own `dispatch`
  refuses it.
- **A value from a view hook or a spec's provider outranks the validated one** of the same key.
- **`SelectorSpec.filter_set` replaces `DjangoFilterBackend`** on a list, and setting both is
  refused at `as_view()`. Do not add another way to filter.
- **A `PATCH` over a `DataclassSerializer` is validated whole**, as a `PUT` is, because that
  serializer cannot take a partial call.
- **`enable_openapi()` imports inside the function**, so that drf-spectacular stays optional.
- **No module imports a Django model at its top level**: a project may import the package
  before `django.setup()`. Type such a value as `Any`, as `types/http_extras.py` types the user.
- **`TypeVar` and `Generic`, not PEP 695 syntax**, everywhere: do not modernise them in passing.

## Traps

- A function stored as a class attribute is bound when read from the instance. Read a callable
  set on a view with `get_class_attr(self, "name")` from `views/utils.py`.
- `DataclassSerializer` cannot work out a field typed `Any`. Give it a real type.
- A mixin that does not inherit from `GenericAPIView` declares what it reads from the view
  (`action: str`, `request: Any`) on the class, or ty refuses the attribute.

## Tests

- When several checks can refuse the same input, choose an input that only the check under
  test refuses, and assert its message.
- Coverage sees `if a and b` as one branch. Have a test that fails without each condition.
- Reuse the models in `tests/testapp/` before adding one.

## Types

- `Any` is allowed at the DRF and Django integration boundaries; avoid it inside the package.
- A dataclass rather than a `dict[str, Any]`.

## Releases

- A merge to `main` publishes only when the version in `version.py` has no tag yet. A release
  is a PR from `release/X.Y.Z` that includes `make release-bump VERSION=X.Y.Z`.
- If a step of the release job fails, re-run the job, whichever step it was. Do not push the
  tag by hand: it stands for a finished upload, so the re-run would never make one.
- PyPI trusts the workflow file `release.yml` and the environment `pypi` by name. Renaming
  either breaks the next release, and no check here fails first.
