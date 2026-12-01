from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from vendors.models import Vendor

from .models import AnomalyAlert, Invoice, InvoiceLineItem, PaymentSchedule


class InvoiceApiTests(APITestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(
            username="api-owner",
            password="test-password",
        )
        self.other_owner = get_user_model().objects.create_user(
            username="other-owner",
            password="test-password",
        )
        self.vendor = Vendor.objects.create(owner=self.owner, name="Fresh Foods")
        self.other_vendor = Vendor.objects.create(owner=self.other_owner, name="Other Foods")

    def test_health_endpoint_checks_database_readiness(self):
        response = self.client.get("/health/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_api_requires_authentication_and_scopes_vendors(self):
        response = self.client.get("/api/vendors/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        self.client.force_authenticate(self.owner)
        response = self.client.get("/api/vendors/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item["id"] for item in response.data], [self.vendor.pk])

    def test_owner_can_create_vendor_and_owner_is_server_assigned(self):
        self.client.force_authenticate(self.owner)

        response = self.client.post(
            "/api/vendors/",
            {"name": "New Supplier", "owner": self.other_owner.pk},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["owner"], self.owner.pk)

    @patch("invoices.upload_service.publish_event")
    def test_invoice_upload_api_reuses_event_pipeline(self, publish_event):
        self.client.force_authenticate(self.owner)

        response = self.client.post(
            "/api/invoices/upload/",
            {
                "vendor": self.vendor.pk,
                "file": SimpleUploadedFile("bill.txt", b"invoice content"),
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        invoice = Invoice.objects.get(pk=response.data["id"])
        self.assertEqual(invoice.vendor, self.vendor)
        self.assertEqual(publish_event.call_args.args[0], "invoice.uploaded")

    @patch("invoices.upload_service.publish_event")
    def test_invoice_upload_api_rejects_duplicate_file(self, publish_event):
        self.client.force_authenticate(self.owner)
        first = self.client.post(
            "/api/invoices/upload/",
            {
                "vendor": self.vendor.pk,
                "file": SimpleUploadedFile("first.txt", b"same invoice"),
            },
            format="multipart",
        )
        duplicate = self.client.post(
            "/api/invoices/upload/",
            {
                "vendor": self.vendor.pk,
                "file": SimpleUploadedFile("copy.txt", b"same invoice"),
            },
            format="multipart",
        )

        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(duplicate.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Invoice.objects.count(), 1)
        publish_event.assert_called_once()

    def test_invoice_api_does_not_expose_other_owners_records(self):
        invoice = Invoice.objects.create(
            vendor=self.other_vendor,
            file=SimpleUploadedFile("private.txt", b"private"),
            file_hash="a" * 64,
        )
        self.addCleanup(invoice.file.delete, save=False)
        self.client.force_authenticate(self.owner)

        response = self.client.get(f"/api/invoices/{invoice.pk}/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_approval_and_payment_schedule_api(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("approved.txt", b"approved"),
            file_hash="b" * 64,
            status=Invoice.Status.EXTRACTED,
            total_amount="18.25",
            currency="USD",
        )
        self.addCleanup(invoice.file.delete, save=False)
        InvoiceLineItem.objects.create(
            invoice=invoice,
            line_number=1,
            raw_description="Apples",
            quantity="1",
            unit_price="18.25",
            total_price="18.25",
        )
        self.client.force_authenticate(self.owner)

        approval = self.client.post(f"/api/invoices/{invoice.pk}/approve/")
        self.assertEqual(approval.status_code, status.HTTP_200_OK)
        self.assertEqual(approval.data["status"], Invoice.Status.APPROVED)

        payment = self.client.post(
            "/api/payment-schedules/schedule/",
            {
                "invoice": invoice.pk,
                "scheduled_for": (timezone.localdate() + timedelta(days=1)).isoformat(),
            },
            format="json",
        )
        self.assertEqual(payment.status_code, status.HTTP_201_CREATED)
        self.assertEqual(payment.data["status"], PaymentSchedule.Status.SCHEDULED)

    def test_alert_resolution_endpoint_is_owner_scoped(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("flagged.txt", b"flagged"),
            file_hash="c" * 64,
            status=Invoice.Status.FLAGGED,
        )
        self.addCleanup(invoice.file.delete, save=False)
        alert = AnomalyAlert.objects.create(
            invoice=invoice,
            alert_key="review:1",
            alert_type=AnomalyAlert.AlertType.UNMATCHED_ITEM,
            details="No catalog match.",
        )
        self.client.force_authenticate(self.other_owner)

        response = self.client.post(f"/api/anomaly-alerts/{alert.pk}/resolve/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        alert.refresh_from_db()
        self.assertFalse(alert.is_resolved)

    def test_owner_can_resolve_alert(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("owned-flagged.txt", b"flagged"),
            file_hash="d" * 64,
            status=Invoice.Status.FLAGGED,
        )
        self.addCleanup(invoice.file.delete, save=False)
        alert = AnomalyAlert.objects.create(
            invoice=invoice,
            alert_key="review:owned",
            alert_type=AnomalyAlert.AlertType.UNMATCHED_ITEM,
            details="No catalog match.",
        )
        self.client.force_authenticate(self.owner)

        response = self.client.post(f"/api/anomaly-alerts/{alert.pk}/resolve/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        alert.refresh_from_db()
        self.assertTrue(alert.is_resolved)

    @override_settings(INVOICE_INGESTION_WEBHOOK_SECRET="test-webhook-secret")
    @patch("invoices.upload_service.publish_event")
    def test_email_webhook_requires_secret_and_queues_invoice(self, publish_event):
        denied = self.client.post(
            "/api/intake/email/",
            {
                "vendor": self.vendor.pk,
                "file": SimpleUploadedFile("emailed.pdf", b"not-real-pdf"),
            },
            format="multipart",
        )
        self.assertEqual(denied.status_code, status.HTTP_403_FORBIDDEN)

        accepted = self.client.post(
            "/api/intake/email/",
            {
                "vendor": self.vendor.pk,
                "file": SimpleUploadedFile("emailed.pdf", b"not-real-pdf"),
            },
            format="multipart",
            HTTP_X_INVOICE_WEBHOOK_SECRET="test-webhook-secret",
        )

        self.assertEqual(accepted.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(Invoice.objects.count(), 1)
        publish_event.assert_called_once()

    def test_token_authentication_endpoint(self):
        response = self.client.post(
            reverse("api-token-auth"),
            {"username": "api-owner", "password": "test-password"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("token", response.data)
