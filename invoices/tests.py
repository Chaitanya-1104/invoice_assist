import hashlib
import json
from decimal import Decimal
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.files.storage import default_storage
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from vendors.models import Vendor

from .approval import approve_invoice
from .events import publish_event
from .extraction_consumer import handle_extraction_message
from .models import AnomalyAlert, CatalogItem, Invoice, InvoiceLineItem
from .models import PaymentSchedule
from .payments import cancel_payment_schedule, schedule_payment
from .status_consumer import handle_status_message


class InvoiceTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="owner", password="test")
        self.vendor = Vendor.objects.create(owner=self.owner, name="Fresh Foods")

    def test_invoice_starts_pending(self):
        content = b"test"
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("bill.txt", content),
            file_hash=hashlib.sha256(content).hexdigest(),
        )
        self.assertEqual(invoice.status, Invoice.Status.PENDING)
        self.assertTrue(default_storage.exists(invoice.file.name))
        invoice.file.delete()

    @patch("invoices.upload_service.publish_event")
    def test_upload_publishes_invoice_uploaded(self, publish):
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("invoice-upload"),
            {
                "vendor": self.vendor.pk,
            "file": SimpleUploadedFile("bill.txt", b"invoice bytes"),
            },
        )
        self.assertRedirects(response, reverse("invoice-list"))
        invoice = Invoice.objects.get(vendor=self.vendor)
        self.assertEqual(publish.call_args.args[0], "invoice.uploaded")
        self.assertTrue(default_storage.exists(invoice.file.name))
        invoice.file.delete()

    @patch("invoices.upload_service.publish_event", side_effect=OSError("broker unavailable"))
    def test_failed_publish_removes_invoice_and_shows_error(self, publish):
        self.client.force_login(self.owner)
        with self.assertLogs("invoices.upload_service", level="ERROR"):
            response = self.client.post(
                reverse("invoice-upload"),
                {
                    "vendor": self.vendor.pk,
                    "file": SimpleUploadedFile("bill.txt", b"invoice bytes"),
                },
                follow=True,
            )
        self.assertContains(response, "RabbitMQ is unavailable")
        self.assertFalse(Invoice.objects.filter(vendor=self.vendor).exists())
        publish.assert_called_once()

    def test_verified_event_moves_invoice_to_processing(self):
        content = b"valid invoice"
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("valid.txt", content),
            file_hash=hashlib.sha256(content).hexdigest(),
        )
        self.addCleanup(invoice.file.delete, save=False)
        channel = Mock()
        event = {
            "event_type": "invoice.verified",
            "invoice_id": invoice.pk,
            "file_hash": invoice.file_hash,
        }

        handle_status_message(
            channel,
            SimpleNamespace(delivery_tag=7),
            None,
            json.dumps(event).encode(),
        )

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.PROCESSING)
        channel.basic_ack.assert_called_once_with(delivery_tag=7)

    def test_rejected_event_flags_invoice(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor, file=SimpleUploadedFile("bad.txt", b"bad file"), file_hash="a" * 64
        )
        self.addCleanup(invoice.file.delete, save=False)
        channel = Mock()
        event = {
            "event_type": "invoice.rejected",
            "invoice_id": invoice.pk,
            "file_hash": invoice.file_hash,
            "reason": "unsupported MIME type",
        }

        handle_status_message(
            channel,
            SimpleNamespace(delivery_tag=8),
            None,
            json.dumps(event).encode(),
        )

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.FLAGGED)
        channel.basic_ack.assert_called_once_with(delivery_tag=8)

    def test_extraction_failed_event_moves_processing_invoice_to_failed(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("verified.txt", b"verified"),
            file_hash="b" * 64,
            status=Invoice.Status.PROCESSING,
        )
        self.addCleanup(invoice.file.delete, save=False)
        channel = Mock()
        event = {
            "event_type": "invoice.extraction_failed",
            "invoice_id": invoice.pk,
            "file_hash": invoice.file_hash,
        }

        handle_status_message(
            channel,
            SimpleNamespace(delivery_tag=10),
            None,
            json.dumps(event).encode(),
        )

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.FAILED)
        channel.basic_ack.assert_called_once_with(delivery_tag=10)

    def test_extracted_event_persists_line_items_idempotently(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("verified.txt", b"verified"),
            file_hash="c" * 64,
        )
        self.addCleanup(invoice.file.delete, save=False)
        CatalogItem.objects.create(
            vendor=self.vendor,
            item_name="Apples",
            currency="USD",
            last_approved_price="5.00",
        )
        CatalogItem.objects.create(
            vendor=self.vendor,
            item_name="Bread",
            currency="USD",
            last_approved_price="2.00",
        )
        event = {
            "event_type": "invoice.extracted",
            "invoice_id": invoice.pk,
            "file_hash": invoice.file_hash,
            "invoice_number": "INV-12",
            "currency": "USD",
            "total_amount": "12.50",
            "items": [
                {
                    "description": "Apples",
                    "quantity": "2",
                    "unit_price": "5.00",
                    "tax_amount": "0.50",
                    "total_price": "10.50",
                },
                {
                    "description": "Bread",
                    "quantity": "1",
                    "unit_price": "2.00",
                    "tax_amount": "0.00",
                    "total_price": "2.00",
                },
            ],
        }
        channel = Mock()
        method = SimpleNamespace(delivery_tag=11)

        for _ in range(2):
            handle_extraction_message(channel, method, None, json.dumps(event).encode())

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.EXTRACTED)
        self.assertEqual(invoice.total_amount, 12.5)
        self.assertEqual(invoice.currency, "USD")
        self.assertEqual(invoice.invoice_number, "INV-12")
        self.assertEqual(InvoiceLineItem.objects.filter(invoice=invoice).count(), 2)
        self.assertEqual(
            list(invoice.line_items.values_list("raw_description", flat=True)),
            ["Apples", "Bread"],
        )
        self.assertEqual(channel.basic_ack.call_count, 2)

        status_channel = Mock()
        handle_status_message(
            status_channel,
            SimpleNamespace(delivery_tag=13),
            None,
            json.dumps(
                {
                    "event_type": "invoice.verified",
                    "invoice_id": invoice.pk,
                    "file_hash": invoice.file_hash,
                }
            ).encode(),
        )
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.EXTRACTED)
        status_channel.basic_ack.assert_called_once_with(delivery_tag=13)

    def test_price_increase_over_vendor_threshold_flags_invoice(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("price-change.txt", b"invoice"),
            file_hash="1" * 64,
        )
        self.addCleanup(invoice.file.delete, save=False)
        CatalogItem.objects.create(
            vendor=self.vendor,
            item_name="Apples",
            currency="USD",
            last_approved_price="5.00",
        )
        event = {
            "event_type": "invoice.extracted",
            "invoice_id": invoice.pk,
            "file_hash": invoice.file_hash,
            "invoice_number": "INV-PRICE",
            "currency": "USD",
            "total_amount": "6.00",
            "items": [
                {
                    "description": " apples ",
                    "quantity": "1",
                    "unit_price": "6.00",
                    "tax_amount": "0.00",
                    "total_price": "6.00",
                }
            ],
        }
        channel = Mock()
        method = SimpleNamespace(delivery_tag=15)

        for _ in range(2):
            handle_extraction_message(channel, method, None, json.dumps(event).encode())

        invoice.refresh_from_db()
        alert = AnomalyAlert.objects.get(invoice=invoice)
        self.assertEqual(invoice.status, Invoice.Status.FLAGGED)
        self.assertEqual(alert.alert_type, AnomalyAlert.AlertType.PRICE_HIKE)
        self.assertEqual(alert.expected_value, 5)
        self.assertEqual(alert.actual_value, 6)
        self.assertEqual(AnomalyAlert.objects.filter(invoice=invoice).count(), 1)

    def test_line_math_mismatch_creates_anomaly(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("math-mismatch.txt", b"invoice"),
            file_hash="2" * 64,
        )
        self.addCleanup(invoice.file.delete, save=False)
        CatalogItem.objects.create(
            vendor=self.vendor,
            item_name="Apples",
            currency="USD",
            last_approved_price="5.00",
        )
        event = {
            "event_type": "invoice.extracted",
            "invoice_id": invoice.pk,
            "file_hash": invoice.file_hash,
            "currency": "USD",
            "total_amount": "12.00",
            "items": [
                {
                    "description": "Apples",
                    "quantity": "2",
                    "unit_price": "5.00",
                    "tax_amount": "0.00",
                    "total_price": "12.00",
                }
            ],
        }
        channel = Mock()

        handle_extraction_message(
            channel,
            SimpleNamespace(delivery_tag=16),
            None,
            json.dumps(event).encode(),
        )

        invoice.refresh_from_db()
        alert = AnomalyAlert.objects.get(invoice=invoice)
        self.assertEqual(invoice.status, Invoice.Status.FLAGGED)
        self.assertEqual(alert.alert_type, AnomalyAlert.AlertType.MATH_MISMATCH)
        self.assertEqual(alert.expected_value, 10)
        self.assertEqual(alert.actual_value, 12)

    def test_invoice_total_mismatch_creates_anomaly(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("invoice-total.txt", b"invoice"),
            file_hash="5" * 64,
        )
        self.addCleanup(invoice.file.delete, save=False)
        CatalogItem.objects.create(
            vendor=self.vendor,
            item_name="Apples",
            currency="USD",
            last_approved_price="5.00",
        )
        event = {
            "event_type": "invoice.extracted",
            "invoice_id": invoice.pk,
            "file_hash": invoice.file_hash,
            "currency": "USD",
            "total_amount": "11.00",
            "items": [
                {
                    "description": "Apples",
                    "quantity": "2",
                    "unit_price": "5.00",
                    "tax_amount": "0.00",
                    "total_price": "10.00",
                }
            ],
        }
        channel = Mock()

        handle_extraction_message(
            channel,
            SimpleNamespace(delivery_tag=18),
            None,
            json.dumps(event).encode(),
        )

        invoice.refresh_from_db()
        alert = AnomalyAlert.objects.get(invoice=invoice)
        self.assertEqual(invoice.status, Invoice.Status.FLAGGED)
        self.assertEqual(alert.alert_type, AnomalyAlert.AlertType.MATH_MISMATCH)
        self.assertEqual(alert.expected_value, 10)
        self.assertEqual(alert.actual_value, 11)

    def test_duplicate_invoice_number_creates_alert(self):
        previous = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("previous.txt", b"previous"),
            file_hash="3" * 64,
            invoice_number="INV-DUP-1",
            total_amount="10.00",
            status=Invoice.Status.APPROVED,
        )
        self.addCleanup(previous.file.delete, save=False)
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("duplicate.txt", b"duplicate"),
            file_hash="4" * 64,
        )
        self.addCleanup(invoice.file.delete, save=False)
        CatalogItem.objects.create(
            vendor=self.vendor,
            item_name="Apples",
            currency="USD",
            last_approved_price="10.00",
        )
        event = {
            "event_type": "invoice.extracted",
            "invoice_id": invoice.pk,
            "file_hash": invoice.file_hash,
            "invoice_number": "inv-dup-1",
            "currency": "USD",
            "total_amount": "10.00",
            "items": [
                {
                    "description": "Apples",
                    "quantity": "1",
                    "unit_price": "10.00",
                    "tax_amount": "0.00",
                    "total_price": "10.00",
                }
            ],
        }
        channel = Mock()

        handle_extraction_message(
            channel,
            SimpleNamespace(delivery_tag=17),
            None,
            json.dumps(event).encode(),
        )

        invoice.refresh_from_db()
        alert = AnomalyAlert.objects.get(invoice=invoice)
        self.assertEqual(invoice.status, Invoice.Status.FLAGGED)
        self.assertEqual(alert.alert_type, AnomalyAlert.AlertType.DUPLICATE_BILL)

    def test_approval_updates_catalog_baselines_from_approved_prices(self):
        catalog_item = CatalogItem.objects.create(
            vendor=self.vendor,
            item_name="Apples",
            currency="USD",
            last_approved_price="5.00",
            average_price="5.00",
        )
        previous = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("approved-before.txt", b"invoice"),
            file_hash="6" * 64,
            status=Invoice.Status.APPROVED,
            currency="USD",
        )
        self.addCleanup(previous.file.delete, save=False)
        InvoiceLineItem.objects.create(
            invoice=previous,
            catalog_item=catalog_item,
            line_number=1,
            raw_description="Apples",
            quantity="1",
            unit_price="5.00",
            total_price="5.00",
        )
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("approved-now.txt", b"invoice"),
            file_hash="7" * 64,
            status=Invoice.Status.EXTRACTED,
            currency="USD",
        )
        self.addCleanup(invoice.file.delete, save=False)
        InvoiceLineItem.objects.create(
            invoice=invoice,
            catalog_item=catalog_item,
            line_number=1,
            raw_description="Apples",
            quantity="1",
            unit_price="7.00",
            total_price="7.00",
        )

        approved = approve_invoice(invoice.pk, self.owner)
        catalog_item.refresh_from_db()
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.APPROVED)
        self.assertEqual(invoice.approved_by, self.owner)
        self.assertIsNotNone(invoice.approved_at)
        self.assertEqual(catalog_item.last_approved_price, Decimal("7.00"))
        self.assertEqual(catalog_item.average_price, Decimal("6.00"))

        approve_invoice(invoice.pk, self.owner)
        catalog_item.refresh_from_db()
        self.assertEqual(catalog_item.average_price, Decimal("6.00"))
        self.assertEqual(approved.pk, invoice.pk)

    def test_approval_requires_all_anomaly_alerts_to_be_resolved(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("flagged.txt", b"invoice"),
            file_hash="8" * 64,
            status=Invoice.Status.FLAGGED,
        )
        self.addCleanup(invoice.file.delete, save=False)
        AnomalyAlert.objects.create(
            invoice=invoice,
            alert_key="price-hike:1",
            alert_type=AnomalyAlert.AlertType.PRICE_HIKE,
            details="Price exceeded the approved baseline.",
        )

        with self.assertRaisesMessage(ValidationError, "Resolve all anomaly alerts"):
            approve_invoice(invoice.pk, self.owner)

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.FLAGGED)
        self.assertIsNone(invoice.approved_at)

    def test_approval_does_not_mix_catalog_prices_across_currencies(self):
        catalog_item = CatalogItem.objects.create(
            vendor=self.vendor,
            item_name="Apples",
            currency="USD",
            last_approved_price="8.00",
            average_price="8.00",
        )
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("currency-review.txt", b"invoice"),
            file_hash="a1" * 32,
            status=Invoice.Status.FLAGGED,
            currency="CAD",
        )
        self.addCleanup(invoice.file.delete, save=False)
        line_item = InvoiceLineItem.objects.create(
            invoice=invoice,
            catalog_item=catalog_item,
            line_number=1,
            raw_description="Apples",
            quantity="1",
            unit_price="10.00",
            total_price="10.00",
        )
        AnomalyAlert.objects.create(
            invoice=invoice,
            line_item=line_item,
            alert_key="baseline-unavailable:1",
            alert_type=AnomalyAlert.AlertType.BASELINE_UNAVAILABLE,
            details="Currency differs from the catalog baseline.",
            is_resolved=True,
        )

        approve_invoice(invoice.pk, self.owner)

        catalog_item.refresh_from_db()
        self.assertEqual(catalog_item.last_approved_price, Decimal("8.00"))
        self.assertEqual(catalog_item.average_price, Decimal("8.00"))

    def test_non_owner_cannot_approve_invoice(self):
        other_user = get_user_model().objects.create_user(username="other", password="test")
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("owned.txt", b"invoice"),
            file_hash="9" * 64,
            status=Invoice.Status.EXTRACTED,
        )
        self.addCleanup(invoice.file.delete, save=False)

        with self.assertRaisesMessage(ValidationError, "Only the invoice owner"):
            approve_invoice(invoice.pk, other_user)

    def test_schedule_and_cancel_payment_without_charging(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("payment.txt", b"invoice"),
            file_hash="b1" * 32,
            status=Invoice.Status.APPROVED,
            total_amount="23.50",
            currency="USD",
        )
        self.addCleanup(invoice.file.delete, save=False)
        InvoiceLineItem.objects.create(
            invoice=invoice,
            line_number=1,
            raw_description="Apples",
            quantity="1",
            unit_price="23.50",
            total_price="23.50",
        )
        scheduled_for = timezone.localdate() + timedelta(days=2)

        schedule = schedule_payment(invoice.pk, scheduled_for, self.owner)

        self.assertEqual(schedule.status, PaymentSchedule.Status.SCHEDULED)
        self.assertEqual(schedule.amount, Decimal("23.50"))
        self.assertEqual(schedule.currency, "USD")
        self.assertEqual(schedule.created_by, self.owner)
        self.assertEqual(schedule.scheduled_for, scheduled_for)

        cancelled = cancel_payment_schedule(schedule.pk, self.owner)
        self.assertEqual(cancelled.status, PaymentSchedule.Status.CANCELLED)
        self.assertIsNotNone(cancelled.cancelled_at)

        rescheduled = schedule_payment(
            invoice.pk,
            timezone.localdate() + timedelta(days=3),
            self.owner,
        )
        self.assertEqual(rescheduled.pk, schedule.pk)
        self.assertEqual(rescheduled.status, PaymentSchedule.Status.SCHEDULED)
        self.assertIsNone(rescheduled.cancelled_at)

    def test_payment_schedule_requires_approved_invoice(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("not-approved.txt", b"invoice"),
            file_hash="c1" * 32,
            status=Invoice.Status.EXTRACTED,
            total_amount="23.50",
            currency="USD",
        )
        self.addCleanup(invoice.file.delete, save=False)

        with self.assertRaisesMessage(ValidationError, "Only approved invoices"):
            schedule_payment(invoice.pk, timezone.localdate(), self.owner)

        self.assertFalse(PaymentSchedule.objects.filter(invoice=invoice).exists())

    def test_extraction_consumer_rejects_mismatched_hash(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("verified.txt", b"verified"),
            file_hash="d" * 64,
            status=Invoice.Status.PROCESSING,
        )
        self.addCleanup(invoice.file.delete, save=False)
        channel = Mock()
        event = {
            "event_type": "invoice.extracted",
            "invoice_id": invoice.pk,
            "file_hash": "e" * 64,
            "currency": "USD",
            "total_amount": "12.50",
            "items": [],
        }

        with self.assertLogs("invoices.extraction_consumer", level="ERROR"):
            handle_extraction_message(
                channel,
                SimpleNamespace(delivery_tag=12),
                None,
                json.dumps(event).encode(),
            )

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.PROCESSING)
        channel.basic_reject.assert_called_once_with(delivery_tag=12, requeue=False)

    def test_extraction_consumer_rejects_excess_quantity_precision(self):
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("verified.txt", b"verified"),
            file_hash="f" * 64,
        )
        self.addCleanup(invoice.file.delete, save=False)
        channel = Mock()
        event = {
            "event_type": "invoice.extracted",
            "invoice_id": invoice.pk,
            "file_hash": invoice.file_hash,
            "currency": "USD",
            "total_amount": "12.50",
            "items": [
                {
                    "description": "Apples",
                    "quantity": "1.2345",
                    "unit_price": "5.00",
                    "tax_amount": "0.00",
                    "total_price": "5.00",
                }
            ],
        }

        with self.assertLogs("invoices.extraction_consumer", level="ERROR"):
            handle_extraction_message(
                channel,
                SimpleNamespace(delivery_tag=14),
                None,
                json.dumps(event).encode(),
            )

        invoice.refresh_from_db()
        self.assertEqual(InvoiceLineItem.objects.filter(invoice=invoice).count(), 0)
        self.assertEqual(invoice.status, Invoice.Status.PENDING)
        channel.basic_reject.assert_called_once_with(delivery_tag=14, requeue=False)

    def test_status_consumer_rejects_event_for_different_file_hash(self):
        content = b"valid invoice"
        invoice = Invoice.objects.create(
            vendor=self.vendor,
            file=SimpleUploadedFile("valid.txt", content),
            file_hash=hashlib.sha256(content).hexdigest(),
        )
        self.addCleanup(invoice.file.delete, save=False)
        channel = Mock()
        event = {
            "event_type": "invoice.verified",
            "invoice_id": invoice.pk,
            "file_hash": "0" * 64,
        }

        with self.assertLogs("invoices.status_consumer", level="ERROR"):
            handle_status_message(
                channel,
                SimpleNamespace(delivery_tag=9),
                None,
                json.dumps(event).encode(),
            )

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.PENDING)
        channel.basic_reject.assert_called_once_with(delivery_tag=9, requeue=False)
        channel.basic_ack.assert_not_called()


class EventPublisherTests(SimpleTestCase):
    @patch("invoices.events.pika.BlockingConnection")
    def test_publish_event_uses_durable_confirmed_message(self, blocking_connection):
        channel = blocking_connection.return_value.channel.return_value

        publish_event("invoice.uploaded", {"event_id": "event-1"})

        channel.exchange_declare.assert_called_once_with(
            exchange="invoice.events",
            exchange_type="topic",
            durable=True,
        )
        channel.confirm_delivery.assert_called_once()
        properties = channel.basic_publish.call_args.kwargs["properties"]
        self.assertEqual(properties.delivery_mode, 2)
        self.assertTrue(channel.basic_publish.call_args.kwargs["mandatory"])
        blocking_connection.return_value.close.assert_called_once()
