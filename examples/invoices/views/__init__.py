from __future__ import annotations

from typing import Any, TypedDict

from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    Affordance,
    Output,
    OutputField,
    Parameter,
    Parameters,
    PermissionCheck,
    Presenter,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    SpecLink,
    SpecRegistry,
    Unrestricted,
)
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework.authentication import BasicAuthentication
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.viewsets import GenericViewSet

from django_spec_rest import (
    DiscriminatedAction,
    SelectorListView,
    SelectorViewSet,
    ServiceCreateMixin,
    ServiceCreateView,
    ServiceUpdateView,
    ServiceViewSet,
    offline_pair,
    offline_view,
    selector_action,
    service_action,
)
from django_spec_rest.openapi import (
    SERVICE_ERROR_METADATA_KEY,
    NotAuthenticatedSerializer,
    PermissionDeniedSerializer,
    ServiceConflictSerializer,
)
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from invoices.impersonation import ActsAsHeader
from invoices.models import Invoice
from invoices.selectors import (
    InvoiceFilter,
    get_invoice,
    invoices_of,
    list_invoices,
    sent_invoices,
)
from invoices.serializers import (
    BlankInvoiceInput,
    CodedInvoiceSerializer,
    InvoiceInput,
    InvoiceSerializer,
    PlainCodedInvoiceSerializer,
    ReceiptChangeInput,
    ReceiptInput,
)
from invoices.services import (
    create_blank_invoice,
    create_invoice,
    send_invoice,
    sending_paused,
    set_receipt,
    set_receipt_change,
    update_invoice,
)

OPEN = (Unrestricted(),)
PRESENTER = SerializerPresenter(InvoiceSerializer)

# What an invoice has reached: nothing yet while it is a draft.
STAGES = (("billed", "Billed"), ("settled", "Settled"))


class InvoiceSummaryPresenter(Presenter):
    """A presenter that is no serializer: the response is the kernel's ``output_schema``.

    ``stage`` is labelled and nullable, which OpenAPI 3.0 spells ``enum`` and ``nullable``."""

    def output(self) -> Output:
        return Output(
            (
                OutputField("customer", "string"),
                OutputField("status", "string", choices=Invoice.STATUS_CHOICES),
                OutputField("stage", "string", choices=STAGES, nullable=True),
            )
        )

    def present(self, value: Invoice) -> dict[str, Any]:
        stage = {
            Invoice.STATUS_DRAFT: None,
            Invoice.STATUS_SENT: "billed",
            Invoice.STATUS_PAID: "settled",
            Invoice.STATUS_VOID: "settled",
        }[value.status]
        return {"customer": value.customer, "status": value.status, "stage": stage}


# The seeds the viewset registers (``InvoiceViewSet.pool_seeds``). A callable
# declaring ``sending_paused`` is handed its value. ``SEND_SPEC`` is served by
# a ``@service_action``, whose seeds ``InvoiceViewSet.as_view()`` checks as it
# checks ``action_specs``: a viewset not registering it is refused at mount,
# naming the seed.
SEEDS = DEFAULT_POOL_SEEDS.extend(sending_paused=sending_paused)

# One row by ``pk``. On a detail route the edge reads ``pk`` from the URL;
# off HTTP the caller passes it as an argument. A nested selector declares no
# ``permissions``: the spec being dispatched is what authorizes, and the kernel
# refuses a nested selector that declares them when the ServiceSpec is built.
INVOICE_LOOKUP = SelectorSpec(
    kind=SelectorKind.RETRIEVE,
    selector=get_invoice,
    reads=Parameters.of(Parameter("pk", "integer", required=True)),
)

LIST_SPEC = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=list_invoices,
    filter_set=InvoiceFilter,
    permissions=OPEN,
    presenter=PRESENTER,
)

RETRIEVE_SPEC = SelectorSpec(
    kind=SelectorKind.RETRIEVE,
    selector=get_invoice,
    reads=Parameters.of(Parameter("pk", "integer", required=True)),
    permissions=OPEN,
    presenter=PRESENTER,
)

CREATE_SPEC = ServiceSpec(
    service=create_invoice,
    validator=SerializerValidator(InvoiceInput),
    permissions=OPEN,
    presenter=PRESENTER,
)

# The second variant of ``/intake/``: a body of its own, so the route's request
# is documented as an ``anyOf`` of the two.
BLANK_SPEC = ServiceSpec(
    service=create_blank_invoice,
    validator=SerializerValidator(BlankInvoiceInput),
    permissions=OPEN,
    presenter=PRESENTER,
)


def invoice_intake(*, data: Any) -> str:
    """Choose the variant from the body: a request naming an amount is a full draft."""
    return "draft" if "amount_cents" in data else "blank"


# One URL, two specs: the request chooses. Each variant is asked what a plain
# ``create`` entry is asked, and the chosen one's own checks decide.
INTAKE = DiscriminatedAction(
    discriminator=invoice_intake, specs={"draft": CREATE_SPEC, "blank": BLANK_SPEC}
)

# A write's target is its own selector's, never ``get_object()``'s.
UPDATE_SPEC = ServiceSpec(
    service=update_invoice,
    validator=SerializerValidator(InvoiceInput),
    instance_selector_spec=INVOICE_LOOKUP,
    permissions=OPEN,
    presenter=PRESENTER,
)

# A ``null`` for ``receipt`` clears the file: the serializer's field allows it,
# and ``SerializerValidator`` hands the service ``""``, the empty file.
RECEIPT_SPEC = ServiceSpec(
    service=set_receipt,
    validator=SerializerValidator(ReceiptInput),
    instance_selector_spec=INVOICE_LOOKUP,
    permissions=OPEN,
    presenter=PRESENTER,
)

# The same clear behind a ``DataclassSerializer``: ``null`` clears, a key left out keeps the file.
RECEIPT_CHANGE_SPEC = ServiceSpec(
    service=set_receipt_change,
    validator=SerializerValidator(ReceiptChangeInput),
    instance_selector_spec=INVOICE_LOOKUP,
    permissions=OPEN,
    presenter=PRESENTER,
)

# Asked of DRF's ``IsAuthenticated`` over HTTP and through the kernel's own
# ``dispatch`` alike. Unavailable (409) while sending is paused, a condition
# reading the registered seed. ``send_invoice`` raises a plain ``ServiceError``
# (422) for an empty invoice, which the spec declares, so the schema documents
# the 422 here and on no other operation.
SEND_SPEC = ServiceSpec(
    service=send_invoice,
    instance_selector_spec=INVOICE_LOOKUP,
    permissions=(DRFPermissionCheck([IsAuthenticated]),),
    presenter=PRESENTER,
    affordances=[
        Affordance(
            code="sending_paused",
            reason="Sending is paused.",
            when=lambda *, sending_paused: not sending_paused,
        )
    ],
    metadata={SERVICE_ERROR_METADATA_KEY: True},
)


class IsStaff(BasePermission):
    """Admits staff only; its ``message`` reaches a caller who is signed in."""

    message = "Only staff can list every invoice."

    def has_permission(self, request: Any, view: Any) -> bool:
        return bool(request.user and request.user.is_staff)


# An adapted DRF class refusing a caller nobody authenticated is answered as a
# DRF view answers it: 401 with the first authenticator's challenge. A signed-in
# caller it refuses is a 403 carrying its ``message``.
STAFF_SPEC = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=list_invoices,
    permissions=(DRFPermissionCheck([IsStaff]),),
    presenter=PRESENTER,
)


class IsDeskCustomer(BasePermission):
    """Admits the caller whose username is the customer the view names, as a nested route does."""

    message = "Only the customer's own desk can list its invoices."

    def has_permission(self, request: Any, view: Any) -> bool:
        return request.user.username == view.kwargs.get("customer")


class _Customer(TypedDict):
    customer: str


def _customer_of(view: Any) -> _Customer:
    return {"customer": view.kwargs["customer"]}


def _desk(*, request: Any) -> dict[str, Any]:
    return {} if request is None else {"customer": request.headers.get("X-Customer")}


# Off REST no URLconf captures ``customer``: a tool mount registers this seed
# under ``view`` (an MCP pool seed, an agents call seed), and the check and the
# provider read the header's customer off it. The spec is unchanged.
CUSTOMER_DESK_VIEW = offline_view(kwargs=_desk)

CUSTOMER_INVOICES_SPEC = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=invoices_of,
    kwargs=_customer_of,
    permissions=(DRFPermissionCheck([IsDeskCustomer]),),
    presenter=PRESENTER,
)


class FindsTheDesk(BasePermission):
    """Admits the desk's own customer, and leaves whose desk it is on the request."""

    def has_permission(self, request: Any, view: Any) -> bool:
        request.desk = view.kwargs.get("customer")
        return request.user.username == request.desk


def _desk_found(view: Any) -> _Customer:
    return {"customer": view.request.desk}


# The check writes on ``request`` and the provider reads it off ``view.request``,
# which are one object on a DRF view. Off REST the two seeds of a pair are too.
CUSTOMER_DESK_PAIR = offline_pair(kwargs=_desk)

DESK_INVOICES_SPEC = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=invoices_of,
    kwargs=_desk_found,
    permissions=(DRFPermissionCheck([FindsTheDesk]),),
    presenter=PRESENTER,
)


class IsSuperuser(PermissionCheck):
    """The kernel's own seat: asked of a principal, with no DRF in it."""

    message = "Only a superuser can list the audited invoices."

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return bool(getattr(principal, "is_superuser", False))


# The same refusals from a kernel check: nobody authenticated gets the 401 with
# the challenge, but only where the denial is the dispatched spec's own check; a
# signed-in caller it refuses is still a 403 carrying its ``message``.
AUDIT_SPEC = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=list_invoices,
    permissions=(IsSuperuser(),),
    presenter=PRESENTER,
)

SUMMARY_SPEC = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=list_invoices,
    permissions=OPEN,
    presenter=InvoiceSummaryPresenter(),
)

SENT_SPEC = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=sent_invoices,
    permissions=OPEN,
    presenter=PRESENTER,
)

# The project's field rule types ``code`` a string; the second seat opts out of it.
CODED_SPEC = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=list_invoices,
    permissions=OPEN,
    presenter=SerializerPresenter(CodedInvoiceSerializer),
)

PLAIN_CODED_SPEC = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=list_invoices,
    permissions=OPEN,
    presenter=SerializerPresenter(PlainCodedInvoiceSerializer, project_registry=False),
)


# The routes each row's affordances lead to, named by URL pattern name: the
# router's ``invoice-detail`` serves ``UPDATE_SPEC`` (as PUT, before PATCH) and
# ``invoice-send`` serves ``SEND_SPEC`` (POST). Built at import, before the
# URLconf that imports this module has any patterns: nothing reverses until a
# response is presented.
INVOICE_ROUTES = SpecRegistry()
INVOICE_ROUTES.register("invoice-detail", UPDATE_SPEC)
INVOICE_ROUTES.register("invoice-send", SEND_SPEC)

LINKED_SPEC = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=list_invoices,
    permissions=OPEN,
    presenter=PRESENTER,
    affordances={
        "update": SpecLink(UPDATE_SPEC, arguments={"pk": "id"}),
        "send": SpecLink(SEND_SPEC, arguments={"pk": "id"}),
    },
)


# The 409 is declared on the methods, not the class: a class decorated before
# ``enable_openapi()`` runs would keep drf-spectacular's own ``AutoSchema``.
@extend_schema_view(
    update=extend_schema(responses={409: ServiceConflictSerializer}),
    partial_update=extend_schema(responses={409: ServiceConflictSerializer}),
)
class InvoiceViewSet(ServiceViewSet):
    """``/invoices/`` and ``/invoices/<pk>/``, plus ``POST /invoices/<pk>/send/``, answers 202."""

    pool_seeds = SEEDS
    action_specs = {
        "list": LIST_SPEC,
        "retrieve": RETRIEVE_SPEC,
        "create": CREATE_SPEC,
        "update": UPDATE_SPEC,
    }

    @service_action(SEND_SPEC, detail=True, methods=["post"], success_status=202)
    def send(self, request: Any, pk: Any = None) -> None:
        """Mark a draft as sent, answered 202."""


class InvoiceImportView(ServiceCreateView):
    """``POST /invoice-imports/``: ``CREATE_SPEC``, whose JSON body its serializer alone answers.

    For a client sending ``5`` for a string, which ``POST /invoices/`` refuses."""

    spec = CREATE_SPEC
    lenient_json_body = True


class InvoiceReceiptView(ServiceUpdateView):
    """``PATCH /invoices/<pk>/receipt/``: a ``null`` clears the file the invoice holds."""

    spec = RECEIPT_SPEC


class InvoiceReceiptChangeView(ServiceUpdateView):
    """``PUT /invoices/<pk>/receipt-change/``: a dataclass body whose ``null`` clears the file."""

    spec = RECEIPT_CHANGE_SPEC


class SentInvoiceListView(SelectorListView):
    """``GET /sent-invoices/``: one selector spec on a standalone view."""

    spec = SENT_SPEC


class LinkedInvoiceListView(SelectorListView):
    """``GET /linked-invoices/``: each row's affordances carry ``href`` and ``method``."""

    spec = LINKED_SPEC
    link_routes = INVOICE_ROUTES
    pool_seeds = SEEDS


class SummaryInvoiceListView(SelectorListView):
    """``GET /invoice-summaries/``: rows presented by a presenter that is no serializer."""

    spec = SUMMARY_SPEC


def _my_invoices(*, user: Any) -> Any:
    return Invoice.objects.filter(customer=user.username)


def _order_invoice(*, data: dict[str, Any], user: Any) -> Invoice:
    return Invoice.objects.create(**{**data, "customer": user.username})


class MyInvoiceViewSet(ActsAsHeader, ServiceViewSet):
    """``/my-invoices/``: the caller's own, or the customer's a member of staff acts as."""

    authentication_classes = [BasicAuthentication]
    action_specs = {
        "list": SelectorSpec(
            kind=SelectorKind.LIST,
            selector=_my_invoices,
            permissions=(DRFPermissionCheck([IsAuthenticated]),),
            presenter=PRESENTER,
        ),
        "create": ServiceSpec(
            service=_order_invoice,
            permissions=(DRFPermissionCheck([IsAuthenticated]),),
            validator=SerializerValidator(InvoiceInput),
            presenter=PRESENTER,
            allow_impersonation=False,
        ),
    }


class StaffInvoiceListView(SelectorListView):
    """``GET /staff-invoices/``: ``BasicAuthentication`` and an adapted DRF class.

    The authenticator's challenge makes an anonymous caller's refusal a 401, not a 403."""

    authentication_classes = [BasicAuthentication]
    spec = STAFF_SPEC


class AuditInvoiceListView(SelectorListView):
    """``GET /audited-invoices/``: ``BasicAuthentication`` and a kernel check.

    An anonymous caller is refused as ``StaffInvoiceListView`` refuses them."""

    authentication_classes = [BasicAuthentication]
    spec = AUDIT_SPEC


class IsStaffMember(BasePermission):
    """The view's own DRF permission class: no spec check asks it."""

    message = "Only staff can open the review queue."

    def has_permission(self, request: Any, view: Any) -> bool:
        return bool(request.user and request.user.is_staff)


# The spec admits everyone, so the schema documents no 403 or 401 of its own: these are
# DRF's refusals, declared with the package's exported bodies.
@extend_schema(
    responses={
        401: OpenApiResponse(NotAuthenticatedSerializer, description="No credentials were sent."),
        403: OpenApiResponse(PermissionDeniedSerializer, description="The caller is not staff."),
    }
)
class ReviewInvoiceListView(SelectorListView):
    """``GET /review-invoices/``: a view-level permission class, not a spec check."""

    authentication_classes = [BasicAuthentication]
    permission_classes = [IsStaffMember]
    spec = LIST_SPEC


class CodedInvoiceViewSet(SelectorViewSet):
    """``GET /coded-invoices/``: the page's ranks handed to the output serializer by a hook."""

    action_specs = {"list": CODED_SPEC}

    def get_list_output_serializer_context(self, page: list[Invoice]) -> dict[str, Any]:
        return {"ranks": {invoice.pk: rank for rank, invoice in enumerate(page, start=1)}}

    @selector_action(PLAIN_CODED_SPEC)
    def plain(self, request: Any) -> Any:
        """Stubbed: the decorator serves the spec."""


class DraftInvoiceViewSet(ServiceCreateMixin, GenericViewSet):
    """``POST /drafts/``: the create mixin first, ``GenericViewSet`` after it.

    The other way round, ``GenericViewSet``'s own schema would document none of the spec."""

    queryset = Invoice.objects.all()
    action_specs = {"create": CREATE_SPEC}


class IntakeViewSet(ServiceCreateMixin, GenericViewSet):
    """``POST /intake/``: one ``create`` action serving ``INTAKE``, a ``DiscriminatedAction``.

    For an endpoint that must keep one URL; one spec per route stays the default."""

    queryset = Invoice.objects.all()
    action_specs = {"create": INTAKE}
