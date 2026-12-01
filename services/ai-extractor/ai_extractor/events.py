import json
from datetime import datetime, timezone
from uuid import uuid4

import pika

from .config import (
    EVENT_EXCHANGE,
    EXTRACTION_QUEUE,
    EXTRACTION_RESULTS_QUEUE,
    RABBITMQ_URL,
    STATUS_QUEUE,
)


def declare_topology(channel):
    channel.exchange_declare(exchange=EVENT_EXCHANGE, exchange_type="topic", durable=True)
    bindings = (
        (EXTRACTION_QUEUE, "invoice.verified"),
        (EXTRACTION_RESULTS_QUEUE, "invoice.extracted"),
        (STATUS_QUEUE, "invoice.extraction_failed"),
    )
    for queue, routing_key in bindings:
        channel.queue_declare(queue=queue, durable=True)
        channel.queue_bind(exchange=EVENT_EXCHANGE, queue=queue, routing_key=routing_key)


def publish_event(event_type, invoice_event, extraction=None, reason=None):
    payload = {
        "event_id": str(uuid4()),
        "event_type": event_type,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "invoice_id": invoice_event["invoice_id"],
        "vendor_id": invoice_event["vendor_id"],
        "file_name": invoice_event["file_name"],
        "file_hash": invoice_event["file_hash"],
    }
    if extraction is not None:
        payload.update(
            {
                "vendor_name": extraction.vendor_name,
                "invoice_number": extraction.invoice_number,
                "currency": extraction.currency,
                "total_amount": (
                    str(extraction.total_amount) if extraction.total_amount is not None else None
                ),
                "items": [
                    {
                        "description": item.description,
                        "quantity": str(item.quantity),
                        "unit_price": str(item.unit_price),
                        "tax_amount": str(item.tax_amount),
                        "total_price": str(item.total_price),
                    }
                    for item in extraction.items
                ],
            }
        )
    if reason is not None:
        payload["reason"] = reason

    connection = pika.BlockingConnection(pika.URLParameters(RABBITMQ_URL))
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
