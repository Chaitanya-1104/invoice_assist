import json
import unittest
from unittest.mock import Mock, patch

from ai_extractor import listener, tasks
from ai_extractor.schema import InvoiceExtraction


INVOICE_EVENT = {
    "event_id": "event-1",
    "event_type": "invoice.verified",
    "invoice_id": 12,
    "vendor_id": 3,
    "file_name": "invoices/2026/04/invoice.pdf",
    "file_hash": "a" * 64,
}

EXTRACTION = InvoiceExtraction.model_validate(
    {
        "vendor_name": "Fresh Foods",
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
            }
        ],
    }
)


class EventListenerTests(unittest.TestCase):
    @patch.object(listener.app, "send_task")
    def test_listener_enqueues_task_before_acknowledging_event(self, send_task):
        channel = Mock()
        listener.handle_message(
            channel,
            Mock(delivery_tag=4),
            None,
            json.dumps(INVOICE_EVENT).encode(),
        )

        send_task.assert_called_once_with(
            "ai_extractor.tasks.extract_invoice",
            args=[INVOICE_EVENT],
            queue="invoice.extract.tasks",
            task_id="event-1",
        )
        channel.basic_ack.assert_called_once_with(delivery_tag=4)
        channel.basic_reject.assert_not_called()

    def test_listener_discards_invalid_file_hash(self):
        channel = Mock()
        event = {**INVOICE_EVENT, "file_hash": "not-a-hash"}

        listener.handle_message(
            channel,
            Mock(delivery_tag=5),
            None,
            json.dumps(event).encode(),
        )

        channel.basic_reject.assert_called_once_with(delivery_tag=5, requeue=False)
        channel.basic_ack.assert_not_called()


class ExtractionTaskTests(unittest.TestCase):
    @patch.object(tasks, "publish_event")
    @patch.object(tasks, "extract_document", return_value=EXTRACTION)
    @patch.object(tasks, "_download_document", return_value=(b"%PDF", "application/pdf"))
    def test_task_publishes_validated_extraction_event(
        self, download_document, extract_document, publish_event
    ):
        tasks.extract_invoice.run(INVOICE_EVENT)

        download_document.assert_called_once_with(INVOICE_EVENT["file_name"])
        extract_document.assert_called_once_with(b"%PDF", "application/pdf", "invoice.pdf")
        publish_event.assert_called_once_with(
            "invoice.extracted",
            INVOICE_EVENT,
            extraction=EXTRACTION,
        )

    def test_task_rejects_non_verified_events(self):
        event = {**INVOICE_EVENT, "event_type": "invoice.uploaded"}
        with self.assertRaisesRegex(ValueError, "invoice.verified"):
            tasks._validate_invoice_event(event)


if __name__ == "__main__":
    unittest.main()
