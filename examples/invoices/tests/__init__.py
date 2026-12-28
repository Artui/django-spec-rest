from __future__ import annotations

import base64
import tempfile

from django.contrib.auth.models import AnonymousUser, User
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.test import RequestFactory, override_settings
from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    NotPermitted,
    PermissionCheckDenied,
    PoolSeeds,
    dispatch,
    spec_input_schema,
    spec_output_schema,
)
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.settings import patched_settings
from drf_spectacular.validation import validate_schema
from rest_framework import status
from rest_framework.test import APITestCase

from invoices.models import Invoice
from invoices.views import (
    CODED_SPEC,
    CREATE_SPEC,
    CUSTOMER_DESK_PAIR,
    CUSTOMER_DESK_VIEW,
    CUSTOMER_INVOICES_SPEC,
    DESK_INVOICES_SPEC,
    LIST_SPEC,
    SEEDS,
    SEND_SPEC,
    UPDATE_SPEC,
    InvoiceViewSet,
    ReviewInvoiceListView,
)


def _basic(username: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()


def _invoice(**fields: object) -> Invoice:
    return Invoice.objects.create(**{"customer": "Acme", "amount_cents": 4200, **fields})


class SpecOnAViewSetTests(APITestCase):
    """The viewset's ``action_specs`` serve list, retrieve, create and update."""

    def test_create_validates_with_the_serializer_and_presents_the_row(self) -> None:
        response = self.client.post("/invoices/", {"customer": "Acme", "amount_cents": 4200})

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["customer"], "Acme")
        self.assertEqual(response.data["status"], Invoice.STATUS_DRAFT)
        self.assertTrue(Invoice.objects.filter(pk=response.data["id"]).exists())

    def test_retrieve_reads_the_pk_from_the_route(self) -> None:
        invoice = _invoice()

        response = self.client.get(f"/invoices/{invoice.pk}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], invoice.pk)

    def test_a_patch_validates_only_what_it_sends(self) -> None:
        invoice = _invoice()

        response = self.client.patch(f"/invoices/{invoice.pk}/", {"notes": "Net 30"})

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        invoice.refresh_from_db()
        self.assertEqual(invoice.notes, "Net 30")

    def test_a_patch_body_naming_another_row_is_refused(self) -> None:
        """The route names the row: a body ``pk`` may repeat it, never contradict it."""
        routed, other = _invoice(), _invoice(customer="Globex")

        response = self.client.patch(
            f"/invoices/{routed.pk}/", {"notes": "Net 30", "pk": other.pk}, format="json"
        )
        repeated = self.client.patch(
            f"/invoices/{routed.pk}/", {"notes": "Net 30", "pk": routed.pk}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(list(response.data), ["pk"])
        self.assertEqual(repeated.status_code, status.HTTP_200_OK, repeated.data)
        routed.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(routed.notes, "Net 30")
        self.assertEqual(other.notes, "")

    def test_a_put_validates_every_required_field(self) -> None:
        invoice = _invoice()

        response = self.client.put(f"/invoices/{invoice.pk}/", {"notes": "Net 30"})

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data), {"customer", "amount_cents"})


class OffHttpTests(APITestCase):
    """The update spec the viewset serves runs through the kernel's ``dispatch``."""

    def test_the_kernel_s_dispatch_runs_the_route_s_spec(self) -> None:
        invoice = _invoice()
        user = User.objects.create_user("clerk")

        result = dispatch(
            UPDATE_SPEC,
            principal=user,
            arguments={"pk": invoice.pk, "customer": "Acme Ltd", "amount_cents": 4200},
        )

        self.assertEqual(result.value.customer, "Acme Ltd")
        invoice.refresh_from_db()
        self.assertEqual(invoice.customer, "Acme Ltd")


class SpecOnAViewTests(APITestCase):
    """``SentInvoiceListView`` serves one selector spec on its own route."""

    def test_the_view_answers_its_selector_s_rows(self) -> None:
        _invoice(customer="Draft Co")
        sent = _invoice(customer="Sent Co", status=Invoice.STATUS_SENT)

        response = self.client.get("/sent-invoices/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([row["id"] for row in response.data], [sent.pk])


class AffordanceLinksTests(APITestCase):
    """``LinkedInvoiceListView`` names each affordance's route and method."""

    def test_each_row_carries_where_and_how_to_call_its_affordances(self) -> None:
        invoice = _invoice(customer="Acme")

        response = self.client.get("/linked-invoices/")

        self.assertEqual(
            response.data[0]["affordances"],
            {
                "update": {
                    "available": True,
                    "href": f"http://testserver/invoices/{invoice.pk}/",
                    "method": "PUT",
                },
                "send": {
                    "available": True,
                    "href": f"http://testserver/invoices/{invoice.pk}/send/",
                    "method": "POST",
                },
            },
        )


class FilterOffTheQueryStringTests(APITestCase):
    """The list spec's ``filter_set`` is fed from the query string."""

    def setUp(self) -> None:
        self.draft = _invoice(customer="Acme")
        self.sent = _invoice(customer="Globex", status=Invoice.STATUS_SENT)

    def test_a_filter_narrows_the_rows(self) -> None:
        response = self.client.get("/invoices/?status=sent")

        self.assertEqual([row["id"] for row in response.data], [self.sent.pk])

    def test_a_lookup_expression_applies(self) -> None:
        response = self.client.get("/invoices/?customer=acm")

        self.assertEqual([row["id"] for row in response.data], [self.draft.pk])

    def test_a_blank_filter_is_absent(self) -> None:
        response = self.client.get("/invoices/?status=")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)

    def test_a_value_the_filter_refuses_is_a_400(self) -> None:
        response = self.client.get("/invoices/?status=lost")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("status", response.data)


class APresenterThatIsNoSerializerTests(APITestCase):
    """``InvoiceSummaryPresenter`` renders a row as a plain dict the kernel declares."""

    def test_a_draft_has_no_stage_and_a_sent_invoice_is_billed(self) -> None:
        _invoice(customer="Draft Co")
        _invoice(customer="Sent Co", status=Invoice.STATUS_SENT)

        rows = {row["customer"]: row for row in self.client.get("/invoice-summaries/").data}

        self.assertEqual(
            rows["Draft Co"], {"customer": "Draft Co", "status": "draft", "stage": None}
        )
        self.assertEqual(rows["Sent Co"]["stage"], "billed")


class OptionsOnADetailRouteTests(APITestCase):
    """OPTIONS describes the route from its specs and runs none of them."""

    def test_allow_names_only_the_methods_a_spec_serves(self) -> None:
        invoice = _invoice()

        response = self.client.options(f"/invoices/{invoice.pk}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        allowed = set(response["Allow"].split(", "))
        # DRF serves HEAD wherever it serves GET; no spec serves DELETE.
        self.assertEqual(allowed, {"GET", "HEAD", "PUT", "PATCH", "OPTIONS"})
        self.assertEqual(
            self.client.delete(f"/invoices/{invoice.pk}/").status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def test_put_is_described_as_a_json_schema_less_the_route_s_capture(self) -> None:
        invoice = _invoice()

        schema = self.client.options(f"/invoices/{invoice.pk}/").data["actions"]["PUT"]

        self.assertEqual(schema["type"], "object")
        self.assertEqual(set(schema["properties"]), {"customer", "amount_cents", "notes"})
        self.assertNotIn("pk", schema["properties"])

    def test_no_stage_of_the_spec_runs(self) -> None:
        # The target lookup would query for the row; OPTIONS asks no selector.
        with self.assertNumQueries(0):
            self.client.options("/invoices/999/")


class ARefusalOfEachStatusTests(APITestCase):
    """How each refusal is answered."""

    def test_an_invalid_body_is_a_400_keyed_by_field(self) -> None:
        # A missing field and a mistyped one are refused together.
        response = self.client.post("/invoices/", {"amount_cents": "many"})

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data), {"customer", "amount_cents"})

    def test_a_permission_check_refusing_is_a_403(self) -> None:
        invoice = _invoice()

        response = self.client.post(f"/invoices/{invoice.pk}/send/")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_a_missing_row_is_a_404(self) -> None:
        self.assertEqual(self.client.get("/invoices/999/").status_code, status.HTTP_404_NOT_FOUND)
        response = self.client.patch("/invoices/999/", {"notes": "x"})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_a_service_conflict_is_a_409(self) -> None:
        invoice = _invoice(status=Invoice.STATUS_SENT)

        response = self.client.patch(f"/invoices/{invoice.pk}/", {"notes": "late"})

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["detail"], "Only a draft invoice can be changed.")

    def test_any_other_service_error_is_a_422(self) -> None:
        user = User.objects.create_user("clerk")
        self.client.force_authenticate(user)
        invoice = _invoice(amount_cents=0)

        response = self.client.post(f"/invoices/{invoice.pk}/send/")

        self.assertEqual(response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY)
        self.assertEqual(response.data["detail"], "An invoice for nothing cannot be sent.")


class DRFPermissionCheckTests(APITestCase):
    """One ``DRFPermissionCheck`` answers over HTTP and through the kernel's ``dispatch``."""

    def setUp(self) -> None:
        self.user = User.objects.create_user("clerk")
        self.invoice = _invoice()

    def test_over_http_an_authenticated_client_is_admitted(self) -> None:
        self.client.force_authenticate(self.user)

        response = self.client.post(f"/invoices/{self.invoice.pk}/send/")

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED, response.data)
        self.assertEqual(response.data["status"], Invoice.STATUS_SENT)

    def test_off_http_the_same_check_admits_a_user(self) -> None:
        result = dispatch(
            SEND_SPEC, principal=self.user, arguments={"pk": self.invoice.pk}, pool_seeds=SEEDS
        )

        self.assertEqual(result.value.status, Invoice.STATUS_SENT)

    def test_off_http_the_same_check_refuses_an_anonymous_principal(self) -> None:
        with self.assertRaises(NotPermitted):
            dispatch(
                SEND_SPEC,
                principal=AnonymousUser(),
                arguments={"pk": self.invoice.pk},
                pool_seeds=SEEDS,
            )

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.STATUS_DRAFT)


class AStandInViewOffRestTests(APITestCase):
    """A tool mount registers ``CUSTOMER_DESK_VIEW``; the DRF spec reads its captures."""

    def setUp(self) -> None:
        self.user = User.objects.create_user("Acme")
        self.ours = _invoice()
        _invoice(customer="Globex")

    def _call(self, customer: str) -> object:
        request = RequestFactory().get("/mcp/", HTTP_X_CUSTOMER=customer)
        return dispatch(
            CUSTOMER_INVOICES_SPEC,
            principal=self.user,
            arguments={},
            pool_seeds=PoolSeeds().extend(view=CUSTOMER_DESK_VIEW),
            call_context={"request": request, "action": "customer_invoices"},
        )

    def test_the_customer_s_own_desk_lists_its_invoices(self) -> None:
        result = self._call("Acme")

        self.assertEqual([invoice.pk for invoice in result.value], [self.ours.pk])

    def test_another_customer_s_desk_is_refused_at_the_caller_stage(self) -> None:
        with self.assertRaises(PermissionCheckDenied) as refused:
            self._call("Globex")

        self.assertEqual(refused.exception.stage, "caller")

    def test_what_a_check_leaves_on_the_request_is_read_off_the_view(self) -> None:
        request = RequestFactory().get("/mcp/", HTTP_X_CUSTOMER="Acme")

        result = dispatch(
            DESK_INVOICES_SPEC,
            principal=self.user,
            arguments={},
            pool_seeds=PoolSeeds().extend(**CUSTOMER_DESK_PAIR),
            call_context={"request": request, "action": "desk_invoices"},
        )

        self.assertEqual([invoice.pk for invoice in result.value], [self.ours.pk])


class AnAnonymousCallerRefusedTests(APITestCase):
    """An adapted DRF class refusing a caller nobody recognised asks them to sign in.

    The view's ``BasicAuthentication`` is the challenge: without one the answer is a 403."""

    def test_an_anonymous_caller_is_a_401_carrying_the_challenge(self) -> None:
        response = self.client.get("/staff-invoices/")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response["WWW-Authenticate"], 'Basic realm="api"')

    def test_a_signed_in_caller_the_class_refuses_is_a_403_with_its_message(self) -> None:
        User.objects.create_user("clerk", password="s3cret")
        self.client.credentials(HTTP_AUTHORIZATION=_basic("clerk", "s3cret"))

        response = self.client.get("/staff-invoices/")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data["detail"], "Only staff can list every invoice.")
        self.assertNotIn("WWW-Authenticate", response)

    def test_a_signed_in_caller_the_class_admits_is_answered(self) -> None:
        User.objects.create_user("boss", password="s3cret", is_staff=True)
        _invoice()
        self.client.credentials(HTTP_AUTHORIZATION=_basic("boss", "s3cret"))

        response = self.client.get("/staff-invoices/")

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(len(response.data), 1)


class AKernelCheckRefusedTests(APITestCase):
    """A kernel ``PermissionCheck`` refusing a caller nobody recognised asks them to sign in.

    The answers are those of the adapted DRF class on ``/staff-invoices/``."""

    def test_an_anonymous_caller_is_a_401_carrying_the_challenge(self) -> None:
        response = self.client.get("/audited-invoices/")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response["WWW-Authenticate"], 'Basic realm="api"')

    def test_a_signed_in_caller_the_check_refuses_is_a_403_with_its_message(self) -> None:
        User.objects.create_user("clerk", password="s3cret", is_staff=True)
        self.client.credentials(HTTP_AUTHORIZATION=_basic("clerk", "s3cret"))

        response = self.client.get("/audited-invoices/")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data["detail"], "Only a superuser can list the audited invoices.")
        self.assertNotIn("WWW-Authenticate", response)

    def test_a_signed_in_caller_the_check_admits_is_answered(self) -> None:
        User.objects.create_superuser("root", password="s3cret")
        _invoice()
        self.client.credentials(HTTP_AUTHORIZATION=_basic("root", "s3cret"))

        response = self.client.get("/audited-invoices/")

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(len(response.data), 1)


class OpenAPISchemaTests(APITestCase):
    """The project generates its schema the documented way.

    Each test asserts the statuses it needs, never the whole set, which may grow."""

    def setUp(self) -> None:
        self.schema = SchemaGenerator().get_schema(request=None, public=True)

    def _body_component(self, path: str, method: str, code: str) -> str:
        response = self.schema["paths"][path][method]["responses"][code]
        return response["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]

    def test_the_detail_lookup_is_typed_from_the_spec_s_read(self) -> None:
        # ``InvoiceViewSet`` sets no ``queryset``: only the specs' ``pk`` read types ``{id}``.
        operations = self.schema["paths"]["/invoices/{id}/"]
        self.assertEqual(set(operations), {"get", "put", "patch"})
        for method, operation in operations.items():
            (parameter,) = [p for p in operation["parameters"] if p["in"] == "path"]
            self.assertEqual((method, parameter["schema"]), (method, {"type": "integer"}))

    def _summary_properties(self, schema: dict) -> dict:
        response = schema["paths"]["/invoice-summaries/"]["get"]["responses"]["200"]
        return response["content"]["application/json"]["schema"]["items"]["properties"]

    def test_the_default_document_validates(self) -> None:
        # OpenAPI 3.0, the default, has no type list and no ``const``, which the kernel writes.
        validate_schema(self.schema)

    def test_a_presenter_that_is_no_serializer_documents_a_nullable_choice_as_an_enum(
        self,
    ) -> None:
        properties = self._summary_properties(self.schema)

        self.assertEqual(
            properties["stage"],
            {"type": "string", "nullable": True, "enum": ["billed", "settled", None]},
        )
        self.assertEqual(
            properties["status"], {"type": "string", "enum": ["draft", "sent", "paid", "void"]}
        )

    def test_a_json_schema_document_keeps_the_kernel_s_nullable_choice(self) -> None:
        with patched_settings({"OAS_VERSION": "3.1.0"}):
            schema = SchemaGenerator().get_schema(request=None, public=True)

        validate_schema(schema)
        stage = self._summary_properties(schema)["stage"]
        self.assertEqual(stage["type"], ["string", "null"])
        self.assertEqual(
            stage["oneOf"],
            [
                {"const": "billed", "title": "Billed"},
                {"const": "settled", "title": "Settled"},
                {"const": None},
            ],
        )

    def test_a_permission_checked_route_documents_its_403(self) -> None:
        self.assertEqual(
            self._body_component("/invoices/{id}/send/", "post", "403"), "PermissionDenied"
        )

    def test_a_route_with_a_challenging_authenticator_documents_its_401_and_403(self) -> None:
        # The route's answers are ``AnAnonymousCallerRefusedTests``'.
        self.assertEqual(self._body_component("/staff-invoices/", "get", "401"), "NotAuthenticated")
        self.assertEqual(self._body_component("/staff-invoices/", "get", "403"), "PermissionDenied")

    def test_the_project_s_schema_class_leaves_a_customer_s_refusals_out(self) -> None:
        # ``MyInvoiceViewSet`` checks its caller behind the same challenge as ``/staff-invoices/``.
        operation = self.schema["paths"]["/my-invoices/"]["get"]
        self.assertIn("200", operation["responses"])
        self.assertFalse({"401", "403"} & set(operation["responses"]))

    def test_the_project_s_schema_class_tags_an_operation_by_its_spec(self) -> None:
        operations = self.schema["paths"]["/invoices/"]
        self.assertEqual(operations["get"]["tags"], ["invoices", "reads"])
        self.assertEqual(operations["post"]["tags"], ["invoices", "writes"])

    def test_a_route_guarded_by_a_kernel_check_documents_its_401_and_403(self) -> None:
        # The route's answers are ``AKernelCheckRefusedTests``'.
        self.assertEqual(
            self._body_component("/audited-invoices/", "get", "401"), "NotAuthenticated"
        )
        self.assertEqual(
            self._body_component("/audited-invoices/", "get", "403"), "PermissionDenied"
        )

    def test_a_refusal_the_service_raises_is_documented_where_it_is_declared(self) -> None:
        # ``update_invoice`` raises it, and only the viewset's ``@extend_schema`` declares it.
        for method in ("put", "patch"):
            with self.subTest(method=method):
                self.assertEqual(
                    self._body_component("/invoices/{id}/", method, "409"), "ServiceConflict"
                )

    def test_the_send_documents_the_status_its_decorator_declares(self) -> None:
        # ``success_status=202`` on ``send``: the schema follows the keyword.
        responses = self.schema["paths"]["/invoices/{id}/send/"]["post"]["responses"]

        self.assertIn("202", responses)
        self.assertNotIn("200", responses)

    def test_the_422_is_documented_where_the_spec_declares_it(self) -> None:
        self.assertEqual(
            self._body_component("/invoices/{id}/send/", "post", "422"), "ServiceError"
        )
        # ``SEND_SPEC`` declares it in its ``metadata``; the create declares none.
        self.assertNotIn("422", self.schema["paths"]["/invoices/"]["post"]["responses"])

    def test_a_view_level_permission_class_declares_the_exported_bodies(self) -> None:
        self.assertEqual(
            self._body_component("/review-invoices/", "get", "401"), "NotAuthenticated"
        )
        self.assertEqual(
            self._body_component("/review-invoices/", "get", "403"), "PermissionDenied"
        )
        # The view declares these with the exported serializers; its spec admits everyone.
        responses = self.schema["paths"]["/review-invoices/"]["get"]["responses"]
        self.assertEqual(responses["401"]["description"], "No credentials were sent.")
        self.assertEqual(responses["403"]["description"], "The caller is not staff.")
        self.assertNotIn("403", self.schema["paths"]["/invoices/"]["get"]["responses"])
        self.assertIs(ReviewInvoiceListView.spec, LIST_SPEC)

    def test_a_viewset_of_a_mixin_before_generic_viewset_documents_its_spec_s_bodies(self) -> None:
        # ``DraftInvoiceViewSet`` sets no ``schema``: it inherits the mixin's.
        operation = self.schema["paths"]["/drafts/"]["post"]
        body = operation["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        self.assertEqual(body.rsplit("/", 1)[-1], "InvoiceInput")
        self.assertEqual(self._body_component("/drafts/", "post", "201"), "Invoice")
        self.assertIn("400", operation["responses"])
        created = self.schema["paths"]["/invoices/"]["post"]
        self.assertEqual(operation["requestBody"], created["requestBody"])
        self.assertEqual(operation["responses"]["201"], created["responses"]["201"])


class ADiscriminatedActionTests(APITestCase):
    """``IntakeViewSet``: one ``create`` URL, the body choosing between two specs."""

    def test_a_body_naming_an_amount_is_the_draft_variant(self) -> None:
        response = self.client.post(
            "/intake/", {"customer": "Acme", "amount_cents": 4200}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["amount_cents"], 4200)

    def test_any_other_body_is_the_blank_variant(self) -> None:
        response = self.client.post("/intake/", {"customer": "Acme"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["amount_cents"], 0)
        self.assertEqual(Invoice.objects.get(pk=response.data["id"]).customer, "Acme")

    def test_the_chosen_variant_validates_the_body(self) -> None:
        # The draft variant refuses what the blank one would have taken.
        draft = self.client.post(
            "/intake/", {"customer": "Acme", "amount_cents": -1}, format="json"
        )
        blank = self.client.post("/intake/", {}, format="json")

        self.assertEqual(draft.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(draft.data), {"amount_cents"})
        self.assertEqual(blank.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(blank.data), {"customer"})
        self.assertEqual(Invoice.objects.count(), 0)

    def test_only_the_actions_it_composes_are_routed(self) -> None:
        self.assertEqual(
            self.client.get("/intake/").status_code, status.HTTP_405_METHOD_NOT_ALLOWED
        )
        row = _invoice()
        self.assertEqual(
            self.client.get(f"/intake/{row.pk}/").status_code, status.HTTP_404_NOT_FOUND
        )

    def test_the_request_is_one_component_over_both_bodies(self) -> None:
        schema = SchemaGenerator().get_schema(request=None, public=True)
        operation = schema["paths"]["/intake/"]["post"]

        body = operation["requestBody"]
        self.assertTrue(body["required"])
        ref = body["content"]["application/json"]["schema"]["$ref"]
        self.assertEqual(ref.rsplit("/", 1)[-1], "IntakeViewSet_create_Request")
        component = schema["components"]["schemas"]["IntakeViewSet_create_Request"]
        # Not ``oneOf``: a full draft is valid for the blank variant too, its extra key dropped.
        self.assertEqual(
            [member["$ref"].rsplit("/", 1)[-1] for member in component["anyOf"]],
            ["InvoiceInput", "BlankInvoiceInput"],
        )
        self.assertIn("201", operation["responses"])
        self.assertIn("400", operation["responses"])


class SharedSerializerContextTests(APITestCase):
    """The input serializer writes a key the output serializer reads."""

    def test_a_warning_validate_wrote_is_rendered_in_the_answer(self) -> None:
        response = self.client.post("/invoices/", {"customer": "Acme", "amount_cents": 0})

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["warnings"], ["The amount is zero."])

    def test_a_call_whose_validate_wrote_nothing_renders_none(self) -> None:
        response = self.client.post("/invoices/", {"customer": "Acme", "amount_cents": 1})

        self.assertEqual(response.data["warnings"], [])


class FieldSchemaRuleTests(APITestCase):
    """The project's rule types a field in the document; one seat opts out of it."""

    def _code(self, component: str) -> dict:
        schema = SchemaGenerator().get_schema(request=None, public=True)
        return schema["components"]["schemas"][component]["properties"]["code"]

    def test_the_project_s_rule_types_the_field(self) -> None:
        self.assertEqual(self._code("CodedInvoice")["type"], "string")

    def test_a_seat_opted_out_documents_the_field_by_its_class(self) -> None:
        self.assertEqual(self._code("PlainCodedInvoice")["type"], "integer")

    def test_a_method_field_is_its_return_hint_where_no_rule_names_it(self) -> None:
        schema = spec_output_schema(CODED_SPEC)

        self.assertIn("'rank': {'type': ['integer', 'null']}", str(schema))


class AListHookTests(APITestCase):
    """``get_list_output_serializer_context(page)`` hands the page's ranks to every row."""

    def test_the_hook_s_key_reaches_the_rows_and_the_ruled_field_renders_its_string(self) -> None:
        first = _invoice(customer="Acme")
        second = _invoice(customer="Beta")

        response = self.client.get("/coded-invoices/")

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        by_code = {row["code"]: row["rank"] for row in response.data}
        self.assertEqual(set(by_code), {f"INV-{first.pk}", f"INV-{second.pk}"})
        self.assertEqual(sorted(by_code.values()), [1, 2])

    def test_an_action_with_no_hook_of_its_own_gets_no_ranks(self) -> None:
        _invoice(customer="Acme")

        response = self.client.get("/coded-invoices/plain/")

        self.assertEqual([row["rank"] for row in response.data], [None])


class ASeedTheViewSetRegistersTests(APITestCase):
    """``InvoiceViewSet.pool_seeds`` hands ``sending_paused`` to the send spec's condition."""

    def setUp(self) -> None:
        self.client.force_authenticate(User.objects.create_user("clerk"))
        self.invoice = _invoice()

    def test_while_sending_is_paused_the_send_is_a_409(self) -> None:
        with self.settings(INVOICES_SENDING_PAUSED=True):
            response = self.client.post(f"/invoices/{self.invoice.pk}/send/")

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["code"], "sending_paused")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.STATUS_DRAFT)

    def test_otherwise_the_invoice_is_sent(self) -> None:
        response = self.client.post(f"/invoices/{self.invoice.pk}/send/")

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED, response.data)

    def test_a_viewset_not_registering_it_is_refused_at_as_view(self) -> None:
        """The decorated action's seeds are the viewset's, checked at mount."""
        with self.assertRaisesRegex(
            ImproperlyConfigured, r"InvoiceViewSet\.send: .*sending_paused"
        ):
            InvoiceViewSet.as_view({"post": "send"}, pool_seeds=DEFAULT_POOL_SEEDS)


class AViewLevelPermissionClassRefusedTests(APITestCase):
    """The refusals ``ReviewInvoiceListView`` declares are the ones it answers."""

    def test_an_anonymous_caller_is_a_401_carrying_the_challenge(self) -> None:
        response = self.client.get("/review-invoices/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.headers["WWW-Authenticate"], 'Basic realm="api"')

    def test_a_signed_in_caller_who_is_not_staff_is_a_403_with_the_class_s_message(self) -> None:
        User.objects.create_user("member", password="pw")
        response = self.client.get("/review-invoices/", HTTP_AUTHORIZATION=_basic("member", "pw"))
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data["detail"], "Only staff can open the review queue.")

    def test_a_staff_caller_is_answered(self) -> None:
        User.objects.create_user("clerk", password="pw", is_staff=True)
        _invoice()
        response = self.client.get("/review-invoices/", HTTP_AUTHORIZATION=_basic("clerk", "pw"))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(len(response.data), 1)


class AMixinViewSetTests(APITestCase):
    """``DraftInvoiceViewSet``: the create mixin over ``GenericViewSet`` serves its spec."""

    def test_a_create_is_validated_and_presented_by_the_spec(self) -> None:
        response = self.client.post("/drafts/", {"customer": "Acme", "amount_cents": 4200})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["customer"], "Acme")
        self.assertEqual(Invoice.objects.count(), 1)

    def test_only_the_actions_it_composes_are_routed(self) -> None:
        self.assertEqual(
            self.client.get("/drafts/").status_code, status.HTTP_405_METHOD_NOT_ALLOWED
        )
        # A row that exists, so a 404 is the absent route and not a missing row.
        row = _invoice()
        self.assertEqual(
            self.client.get(f"/drafts/{row.pk}/").status_code, status.HTTP_404_NOT_FOUND
        )


class ALenientJsonBodyTests(APITestCase):
    """``InvoiceImportView.lenient_json_body``: the serializer alone answers a JSON body."""

    def test_the_serializer_takes_what_it_takes_on_that_view_alone(self) -> None:
        body = {"customer": 5, "amount_cents": "10"}

        response = self.client.post("/invoice-imports/", body, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["customer"], "5")

        refused = self.client.post("/invoices/", body, format="json")
        self.assertEqual(refused.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(str(refused.data["customer"][0]), "Expected a string.")

    def test_a_refusal_is_in_drf_s_words(self) -> None:
        response = self.client.post("/invoice-imports/", {"amount_cents": "x"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(str(response.data["customer"][0]), "This field is required.")
        self.assertEqual(str(response.data["amount_cents"][0]), "A valid integer is required.")

    def test_the_spec_stays_typed_for_every_other_transport(self) -> None:
        self.client.post("/invoice-imports/", {"customer": 5, "amount_cents": 1}, format="json")

        schema = spec_input_schema(CREATE_SPEC)
        self.assertEqual(schema["properties"]["customer"]["type"], "string")
        self.assertEqual(schema["required"], ["customer", "amount_cents"])


class ANullForAFileTests(APITestCase):
    """``PATCH /invoices/<pk>/receipt/``: a JSON ``null`` clears the file the row holds."""

    def test_a_null_clears_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            invoice = _invoice()
            invoice.receipt.save("receipt.txt", ContentFile(b"paid"))

            response = self.client.patch(
                f"/invoices/{invoice.pk}/receipt/", {"receipt": None}, format="json"
            )

            self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
            invoice.refresh_from_db()
            self.assertEqual(invoice.receipt.name, "")


class ANullForADataclassFileTests(APITestCase):
    """``PUT /invoices/<pk>/receipt-change/``: a dataclass body clearing only on a ``null`` sent."""

    def _put(self, body: dict[str, object]) -> Invoice:
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            invoice = _invoice()
            invoice.receipt.save("receipt.txt", ContentFile(b"paid"))

            response = self.client.put(
                f"/invoices/{invoice.pk}/receipt-change/", body, format="json"
            )

            self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
            invoice.refresh_from_db()
            return invoice

    def test_a_null_clears_the_file(self) -> None:
        self.assertEqual(self._put({"receipt": None}).receipt.name, "")

    def test_a_key_left_out_keeps_the_file(self) -> None:
        self.assertTrue(self._put({}).receipt.name.startswith("receipts/receipt"))


class ImpersonationTests(APITestCase):
    """``/my-invoices/`` for a member of staff acting as a customer."""

    def setUp(self) -> None:
        User.objects.create_user("clerk", password="s3cret", is_staff=True)
        User.objects.create_user("ana", password="s3cret")
        _invoice(customer="ana")
        _invoice(customer="bob")

    def _as(self, username: str, **headers: str) -> None:
        self.client.credentials(HTTP_AUTHORIZATION=_basic(username, "s3cret"), **headers)

    def test_staff_see_the_customer_s_rows(self) -> None:
        self._as("clerk", HTTP_X_ACT_AS="ana")

        response = self.client.get("/my-invoices/")

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual([row["customer"] for row in response.data], ["ana"])

    def test_the_policy_refuses_a_customer_who_tries(self) -> None:
        User.objects.create_user("bob", password="s3cret")
        self._as("ana", HTTP_X_ACT_AS="bob")

        self.assertEqual(self.client.get("/my-invoices/").status_code, status.HTTP_403_FORBIDDEN)

    def test_an_unknown_customer_is_refused_as_a_known_one_is(self) -> None:
        User.objects.create_user("bob", password="s3cret")
        User.objects.create_user("gone", password="s3cret", is_active=False)
        for headers in ({"HTTP_AUTHORIZATION": _basic("ana", "s3cret")}, {}):
            answers = []
            for name in ("bob", "gone", "nobody-by-that-name"):
                self.client.credentials(HTTP_X_ACT_AS=name, **headers)
                response = self.client.get("/my-invoices/")
                answers.append((response.status_code, response.data))

            self.assertEqual(answers, [answers[0]] * 3)
            self.assertIn(answers[0][0], (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_a_spec_that_opts_out_is_the_customer_s_alone(self) -> None:
        body = {"customer": "ana", "amount_cents": 100}
        self._as("clerk", HTTP_X_ACT_AS="ana")

        refused = self.client.post("/my-invoices/", body)
        described = self.client.options("/my-invoices/")

        self.assertEqual(refused.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn("POST", described.data.get("actions", {}))
        self._as("ana")
        self.assertEqual(
            self.client.post("/my-invoices/", body).status_code, status.HTTP_201_CREATED
        )
