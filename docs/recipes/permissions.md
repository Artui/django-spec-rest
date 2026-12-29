# DRF permission classes

A route is guarded twice, in order: the view's own `permission_classes`, which
DRF asks in `initial()` before any handler runs, and the spec's `permissions`,
which the kernel's `dispatch` asks. The view's classes guard the route; the
spec's guard the operation, wherever it is served.

## On the spec: `DRFPermissionCheck`

```python
from django_service_specs import ServiceSpec
from rest_framework.permissions import IsAuthenticated

from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck

SEND_SPEC = ServiceSpec(
    service=send_invoice,
    instance_selector_spec=INVOICE_LOOKUP,
    permissions=(DRFPermissionCheck([IsAuthenticated]),),
    presenter=PRESENTER,
)
```

`DRFPermissionCheck` asks every class in order, a fresh instance each time, as
DRF's `get_permissions` does:

- **`has_permission`** against the request and view the call carries. A
  refusal is decided as DRF's view decides it: for a caller the request's
  authenticators did not recognise, `DRFPermissionCheckNotAuthenticated` (a
  `DRFNotAuthenticated`), which DRF answers 401 with the first
  authenticator's challenge, or 403 where it sends none; for anyone else,
  `DRFPermissionCheckDenied` (a `DRFNotPermitted`) with that class's own
  `message` and `code`, which DRF answers 403. A class raising DRF's
  `NotAuthenticated` itself leaves as `DRFNotAuthenticated`, and its
  `PermissionDenied` as `DRFNotPermitted`.
- **`has_object_permission`** of the row a write targets or a retrieve finds,
  when it is a model instance.
- The kernel's question about a set (a bulk call, a collection, a create)
  is allowed: DRF has no such question, and the class-level check has
  already run.

**A chain is asked link by link.** For the kernel's `ActingFor`, each class reads
the link it is asked about as `request.user` and as `view.request.user`. The
view's own `permission_classes` judge the authenticated person alone; see
[A chain and `permission_classes`](impersonation.md#a-chain-and-permission_classes).

A class that reads the raw `request.body` for a person who is not `request.user`
may get Django's `RawPostDataException`: a 500, never an admission. Read
`request.data` instead. On the view's own `permission_classes` the class works,
but judges only the authenticated person, not the other links of a chain.

Each refusal is the kernel's `NotPermitted` as well, so a caller of the
kernel's `dispatch` catches it by the kernel's class. A class answering
`False` is also the kernel's `PermissionCheckDenied`, carrying the
`DRFPermissionCheck` itself as its `check` (inside a combinator too), the spec
and the `stage` the kernel would set: `"caller"` from `has_permission`,
`"target"` from `has_object_permission`. A tool transport ends a run on a
denial about a row, and may hand one about the caller back to the model; a
refusal a class raises itself carries no stage, as the kernel leaves one.

A kernel `PermissionCheck` on the spec is decided by the same rule over HTTP.
The kernel marks a declared check's denial as `PermissionCheckDenied`, at the
class-level check and at the one asked of the row the spec's lookup finds, so
a caller nobody authenticated is asked to (401 with the challenge, or 403
"Authentication credentials were not provided." where the first authenticator
sends none), and anyone else is refused 403 with the check's `message`. The
rule is for a check that answers `False`. A check that raises `NotPermitted`
itself is answered as raised: 403 with that message and no
`WWW-Authenticate`, as DRF answers a permission class that raises
`PermissionDenied`.

Only the spec the view dispatched is decided so. A service's own
`NotPermitted`, such as an author's "Archived invoices are read-only.", is
never a request to sign in, and nor is an inner `dispatch` a service makes
whose check refused: the caller reached the view's spec, so that refusal is
the service's, 403 with its message, though the kernel marks it as it marks
the outer check's denial.

## Off HTTP

The same check runs when the spec is dispatched with no request. It builds an
offline request and view for the principal (`build_offline_context`), so a
class reading `request.user` reads the principal, and `view.action` is the
call context's `action` where one is given. The offline request's query
string is empty, and it has no authenticator, so an anonymous principal is
refused with `NotPermitted`, never asked to authenticate.

A class scoping by a route capture reads `view.kwargs`, which off HTTP no
URLconf fills. Name those arguments in `route_reads`, and the check puts them
on the offline view's `kwargs` before asking:

```python
DRFPermissionCheck([IsProjectMember], route_reads=["project_pk"])
```

```python
from django_service_specs import NotPermitted, dispatch

dispatch(SEND_SPEC, principal=user, arguments={"pk": invoice.pk})  # runs
dispatch(SEND_SPEC, principal=AnonymousUser(), arguments={"pk": invoice.pk})  # NotPermitted
```

The example project asserts both, and the 403 over HTTP.

The same names are filled onto a stand-in view the call carries, where its
`kwargs` do not already hold them.

Where the capture is the server's rather than an argument (a header, the
caller's session), register a stand-in view instead: see
[A stand-in view for MCP and agents](offline-view.md).

## A nested selector declares none

The specs on `instance_selector_spec`, `collection_selector_spec` and
`output_selector_spec` are never asked for their permissions: the spec being
served is what authorizes. The kernel refuses a nested selector that declares
`permissions` when the `ServiceSpec` is built (`ImproperlyConfigured`), so a
check placed there cannot look like it guards something. To nest a selector spec
that is also served on its own, nest `spec.derive(permissions=None)`.
