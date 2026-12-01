import json
from uuid import uuid4

import pika
from django.conf import settings
from django.utils import timezone

EVENT_EXCHANGE = "invoice.events"
VERIFICATION_QUEUE = "invoice.verification"
EXTRACTION_QUEUE = "invoice.extraction"
EXTRACTION_RESULTS_QUEUE = "invoice.extraction-results"
STATUS_QUEUE = "invoice.portal-status"

QUEUE_BINDINGS = (
    (VERIFICATION_QUEUE, "invoice.uploaded"),
    (EXTRACTION_QUEUE, "invoice.verified"),
    (EXTRACTION_RESULTS_QUEUE, "invoice.extracted"),
    (STATUS_QUEUE, "invoice.verified"),
    (STATUS_QUEUE, "invoice.rejected"),
    (STATUS_QUEUE, "invoice.extraction_failed"),
)


def invoice_event(event_type, invoice):
    return {
        "event_id": str(uuid4()),
        "event_type": event_type,
        "occurred_at": timezone.now().isoformat(),
        "invoice_id": invoice.pk,
        "vendor_id": invoice.vendor_id,
        "file_name": invoice.file.name,
        "file_hash": invoice.file_hash,
    }


def declare_topology(channel):
    channel.exchange_declare(exchange=EVENT_EXCHANGE, exchange_type="topic", durable=True)
    for queue, routing_key in QUEUE_BINDINGS:
        channel.queue_declare(queue=queue, durable=True)
        channel.queue_bind(exchange=EVENT_EXCHANGE, queue=queue, routing_key=routing_key)


def publish_event(event_type, payload):
    connection = pika.BlockingConnection(pika.URLParameters(settings.RABBITMQ_URL))
    try:
        channel = connection.channel()
        declare_topology(channel)
        channel.confirm_delivery()
        channel.basic_publish(
            exchange=EVENT_EXCHANGE,
            routing_key=event_type,
            body=json.dumps(payload),
            properties=pika.BasicProperties(
                content_type="application/json",
                delivery_mode=pika.DeliveryMode.Persistent,
                message_id=payload["event_id"],
                type=event_type,
            ),
            mandatory=True,
        )
    finally:
        if connection.is_open:
            connection.close()
