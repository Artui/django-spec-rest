# Example: invoices

A minimal Django project serving kernel specs from
[`django-service-specs`](https://github.com/Artui/django-service-specs) over
Django REST Framework with `django-spec-rest`, on a single resource.

## What it demonstrates

| File | Pattern |
|---|---|
| [`invoices/models/__init__.py`](invoices/models/__init__.py) | A single `Invoice` model |
| [`invoices/services/__init__.py`](invoices/services/__init__.py) | Plain-callable services (`create_blank_invoice` is the intake's second variant) refusing with the kernel's `ServiceConflict` (409) and `ServiceError` (422), and `sending_paused`, the resolver of a registered seed |
| [`invoices/selectors/__init__.py`](invoices/selectors/__init__.py) | Plain-callable selectors, and `InvoiceFilter`, the `django-filter` `FilterSet` the list spec reads off the query string |
| [`invoices/serializers/__init__.py`](invoices/serializers/__init__.py) | `InvoiceInput`, whose `validate()` writes a warning into its `context`, `BlankInvoiceInput`, the intake's second body, `ReceiptInput`, a file that a `null` clears, `ReceiptChangeInput`, the same over a frozen dataclass, and `InvoiceSerializer`, which renders the warning from the same dict |
| [`invoices/views/__init__.py`](invoices/views/__init__.py) | Kernel `ServiceSpec`s and `SelectorSpec`s with a `SerializerValidator`, a `SerializerPresenter` and a `DRFPermissionCheck`; `InvoiceViewSet`, a `ServiceViewSet` serving list, retrieve, create and update from `action_specs` plus `POST /invoices/<pk>/send/` through `@service_action(..., success_status=202)`, registering `SEEDS` on `pool_seeds` for the send spec's affordance condition; `SentInvoiceListView`, one selector spec on a standalone `SelectorListView`, `SummaryInvoiceListView`, a list whose `InvoiceSummaryPresenter` is a kernel `Presenter` and no serializer, declaring a labelled `stage` that admits null, `StaffInvoiceListView`, a standalone view with `BasicAuthentication` whose spec adapts the DRF class `IsStaff`, `AuditInvoiceListView`, the same with a kernel `PermissionCheck`, `IsSuperuser`, `ReviewInvoiceListView`, a view whose own DRF `permission_classes` (`IsStaffMember`, no spec check) refuse the caller, its 401 and 403 declared with `@extend_schema` and the exported `NotAuthenticatedSerializer` and `PermissionDeniedSerializer`, `DraftInvoiceViewSet`, `ServiceCreateMixin` listed before `GenericViewSet` with no `schema` of its own, and `IntakeViewSet`, `ServiceCreateMixin` over `GenericViewSet` whose `create` is `INTAKE`, a `DiscriminatedAction` choosing between `CREATE_SPEC` and `BLANK_SPEC` by the body; `InvoiceImportView`, `CREATE_SPEC` on a view whose `lenient_json_body` has its serializer alone answer a JSON body; `InvoiceReceiptView`, `RECEIPT_SPEC`, whose `ReceiptInput` lets a `null` clear the invoice's file; `InvoiceReceiptChangeView`, `RECEIPT_CHANGE_SPEC`, the same over `ReceiptChangeInput`, a dataclass body |
| [`invoices/api_schema.py`](invoices/api_schema.py) | `InvoicesSchema`, the project's subclass of `ServiceAutoSchema` that `invoices/apps.py` passes to `enable_openapi(schema_class=...)`: `documents_caller_refusals` leaves the 401 and 403 off `/my-invoices/`, and `get_tags` reads the served spec with `resolve_selector_spec` and `resolve_service_spec` |
| [`invoices/field_schemas.py`](invoices/field_schemas.py) | The project's field schema rule (`InvoiceCodeField` is a `string`), named by `SERVICE_SPECS_FIELD_SCHEMA_REGISTRY` in `project/settings.py`; `CodedInvoiceViewSet` in `views` serves `CODED_SPEC` with a `get_list_output_serializer_context(page)` hook, and its `plain` action a seat with `project_registry=False` |
| [`invoices/impersonation.py`](invoices/impersonation.py) | The policy `SERVICE_SPECS_IMPERSONATION_POLICY` names in `project/settings.py`, and `ActsAsHeader`, the `get_principal` hook `MyInvoiceViewSet` in `views` carries: it reads the customer to act as off a header |
| [`invoices/urls.py`](invoices/urls.py) | The router, and the standalone views' routes |
| [`invoices/tests/__init__.py`](invoices/tests/__init__.py) | One test class per behaviour below |

The tests assert, one class each:

| Class | Behaviour |
|---|---|
| `SpecOnAViewSetTests` | A create validated by the serializer and presented by another; a retrieve reading `pk` from the route; a `PATCH` validating only what it sends, refused with a 400 where its body's `pk` names another row than the route's; a `PUT` validating every required field |
| `OffHttpTests` | The viewset's update spec run through the kernel's `dispatch` with no request |
| `SpecOnAViewTests` | A standalone `SelectorListView` answering its selector's rows |
| `FilterOffTheQueryStringTests` | `?status=` and `?customer=` narrowing the list through the spec's `filter_set`; a blank `?status=` read as absent; a value the filter refuses answered 400 under its name |
| `APresenterThatIsNoSerializerTests` | `GET /invoice-summaries/` presenting each row as the dict the kernel's `Presenter` declares, a draft's `stage` null |
| `OptionsOnADetailRouteTests` | `Allow` naming only the methods a spec serves (no `DELETE`, which answers 405); `actions["PUT"]` a JSON Schema object leaving out the route's `pk`; no query run, so no stage of the spec |
| `ARefusalOfEachStatusTests` | 400 keyed by field, 403 from a `DRFPermissionCheck`, 404 for a missing row on a read and on a write, 409 from `ServiceConflict`, 422 from any other `ServiceError` |
| `DRFPermissionCheckTests` | One `DRFPermissionCheck([IsAuthenticated])` admitting an authenticated client over HTTP (the send answering 202), and admitting a user and refusing an anonymous principal with the kernel's `NotPermitted` through the kernel's plain `dispatch` |
| `AnAnonymousCallerRefusedTests` | An adapted DRF class refusing a caller nobody authenticated answering 401 with the first authenticator's `WWW-Authenticate`, and refusing a signed-in one with 403 and the class's own message |
| `AKernelCheckRefusedTests` | A kernel `PermissionCheck` refusing a caller nobody authenticated answering 401 with the first authenticator's `WWW-Authenticate`, refusing a signed-in one with 403 and the check's `message`, and admitting a superuser |
| `OpenAPISchemaTests` | The project generating its schema with drf-spectacular's `AutoSchema` and `enable_openapi(schema_class=InvoicesSchema)`: `/my-invoices/` with no 401 or 403, and each operation tagged by its spec; the 403 of a permission-checked route, the 401 and 403 of the routes whose authenticator sends a challenge (an adapted DRF class and a kernel check), the send documented as 202, the status its decorator declares, and the 409 `update_invoice` raises, declared with `@extend_schema` and the exported `ServiceConflictSerializer`; each asserted present, never the whole response set; the view-level 401 and 403 of `ReviewInvoiceListView` the `PermissionDenied` and `NotAuthenticated` components with no component beside them; `POST /drafts/` documenting `CREATE_SPEC`'s request and response bodies as the viewset's create does; the default document (OpenAPI 3.0) passing `validate_schema` and writing the summary's nullable, labelled `stage` as `nullable` and an `enum` listing `null`; and the same field under 3.1 kept as the kernel writes it (a type list and a `oneOf` of constants) |
| `AViewLevelPermissionClassRefusedTests` | `ReviewInvoiceListView` answering what it declares: 401 with the challenge for an anonymous caller, 403 with the class's `message` for a signed-in non-staff one, the rows for staff |
| `AMixinViewSetTests` | `DraftInvoiceViewSet` serving its `create` spec over HTTP, and routing no action it does not compose |
| `ADiscriminatedActionTests` | `POST /intake/` served by one of two specs the body chooses, each validating its own body (a 400 keyed by the chosen variant's field), no other action routed (a GET answering 405), and the schema documenting the request as one `IntakeViewSet_create_Request` component, an `anyOf` over both bodies, with `requestBody.required`, the 201 and the 400 |
| `SharedSerializerContextTests` | A key the input serializer's `validate()` writes, rendered by the output serializer |
| `ALenientJsonBodyTests` | `POST /invoice-imports/` taking `5` for the string `POST /invoices/` refuses, its refusals in DRF's words, and `CREATE_SPEC`'s input schema typed all the same |
| `ANullForAFileTests` | `PATCH /invoices/<pk>/receipt/` with a JSON `null` clearing the file the invoice holds |
| `ANullForADataclassFileTests` | `PUT /invoices/<pk>/receipt-change/` over a dataclass body: a JSON `null` clearing the file, a key left out keeping it |
| `FieldSchemaRuleTests` | The project's rule typing `InvoiceCodeField` a `string` in the document, and a seat with `project_registry=False` documenting it by its class (`integer`); `get_rank`'s return hint typing the method field in the spec's output schema |
| `AListHookTests` | `get_list_output_serializer_context(page)` handing every row of `GET /coded-invoices/` its rank, and the action with no hook of its own getting none |
| `ASeedTheViewSetRegistersTests` | The send spec's condition reading `sending_paused`, the seed `InvoiceViewSet.pool_seeds` registers: a 409 carrying its `code` while sending is paused, the invoice sent otherwise; the viewset mounted without it refused at `as_view()`, naming the seed |
| `ImpersonationTests` | A member of staff sending `X-Act-As` listing the customer's own invoices on `/my-invoices/`; a customer trying it refused by the policy; the create spec, which sets `allow_impersonation=False`, answering 403 and left out of OPTIONS, and running for the customer; an unknown username refused as a known one is |

## Run it

```bash
cd examples
python manage.py migrate
python manage.py runserver
```

Then exercise the endpoints:

```bash
# Create
curl -X POST http://localhost:8000/invoices/ \
  -H "Content-Type: application/json" \
  -d '{"customer": "Acme", "amount_cents": 4200, "notes": "Thanks!"}'

# List, optionally filtered
curl http://localhost:8000/invoices/
curl "http://localhost:8000/invoices/?status=draft&customer=acm"

# Retrieve, and describe the detail route
curl http://localhost:8000/invoices/1/
curl -X OPTIONS http://localhost:8000/invoices/1/

# Update (PATCH validates only the fields sent)
curl -X PATCH http://localhost:8000/invoices/1/ \
  -H "Content-Type: application/json" \
  -d '{"notes": "Net 30"}'

# Send: refused with 403 here, since the action asks DRF's IsAuthenticated
# and the project configures no authentication
curl -X POST http://localhost:8000/invoices/1/send/

# The standalone view
curl http://localhost:8000/sent-invoices/

# Refused anonymous: 401 with WWW-Authenticate: Basic realm="api" (staff only)
curl -i http://localhost:8000/staff-invoices/

# The same 401 from a kernel PermissionCheck (superuser only)
curl -i http://localhost:8000/audited-invoices/

# The same 401 from the view's own permission class (staff only)
curl -i http://localhost:8000/review-invoices/

# A create served by a mixin viewset
curl -X POST http://localhost:8000/drafts/ \
  -H "Content-Type: application/json" \
  -d '{"customer": "Acme", "amount_cents": 4200}'

# One URL, two specs: a body naming an amount is a full draft, any other a
# blank one for the customer
curl -X POST http://localhost:8000/intake/ \
  -H "Content-Type: application/json" \
  -d '{"customer": "Acme"}'
```

## Run the tests

```bash
python manage.py test invoices
```

From the repository root, `make examples` runs the same suite, as CI does on
every pull request.
