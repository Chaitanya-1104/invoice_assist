import json
import logging
import time

import pika
from django.db import DatabaseError, transaction

from .events import STATUS_QUEUE, declare_topology
from .models import Invoice

logger = logging.getLogger(__name__)


def handle_status_message(channel, method, properties, body):
    try:
        event = json.loads(body)
        if not isinstance(event, dict) or event.get("event_type") not in {
            "invoice.verified",
            "invoice.rejected",
            "invoice.extraction_failed",
        }:
            raise ValueError("Unsupported invoice status event.")
        invoice_id = event.get("invoice_id")
        if isinstance(invoice_id, bool) or not isinstance(invoice_id, int):
            raise ValueError("invoice_id must be an integer.")
        file_hash = event.get("file_hash")
        if not isinstance(file_hash, str):
            raise ValueError("file_hash must be a string.")

        with transaction.atomic():
            invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
            if invoice.file_hash != file_hash:
                raise ValueError("Event file hash does not match the invoice record.")
            next_status = {
                "invoice.verified": Invoice.Status.PROCESSING,
                "invoice.rejected": Invoice.Status.FLAGGED,
                "invoice.extraction_failed": Invoice.Status.FAILED,
            }[event["event_type"]]
            allowed_current_statuses = {
                "invoice.verified": {Invoice.Status.PENDING},
                "invoice.rejected": {Invoice.Status.PENDING, Invoice.Status.PROCESSING},
                "invoice.extraction_failed": {Invoice.Status.PENDING, Invoice.Status.PROCESSING},
            }[event["event_type"]]
            if invoice.status in allowed_current_statuses:
                invoice.status = next_status
                invoice.save(update_fields=["status"])
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
        logger.error("Discarding invalid invoice status event: %s", error)
        channel.basic_reject(delivery_tag=method.delivery_tag, requeue=False)
        return
    except Invoice.DoesNotExist:
        logger.warning("Discarding status event for missing invoice.")
        channel.basic_ack(delivery_tag=method.delivery_tag)
        return
    except (DatabaseError, OSError, pika.exceptions.AMQPError):
        logger.exception("Temporary failure while applying invoice status event.")
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
        return

    channel.basic_ack(delivery_tag=method.delivery_tag)


class InvoiceStatusConsumer:
    def __init__(self, rabbitmq_url):
        self.rabbitmq_url = rabbitmq_url

    def run(self):
        backoff = 1
        while True:
            connection = None
            try:
                connection = pika.BlockingConnection(pika.URLParameters(self.rabbitmq_url))
                channel = connection.channel()
                declare_topology(channel)
                channel.basic_qos(prefetch_count=1)
                channel.basic_consume(
                    queue=STATUS_QUEUE,
                    on_message_callback=handle_status_message,
                )
                logger.info("Waiting for invoice verification and extraction failure events.")
                channel.start_consuming()
                logger.warning("Invoice status consumer stopped; reconnecting.")
            except KeyboardInterrupt:
                logger.info("Stopping invoice status consumer.")
                return
            except (pika.exceptions.AMQPError, OSError):
                logger.exception("Invoice status consumer failed; reconnecting in %s seconds.", backoff)
            finally:
                if connection is not None and connection.is_open:
                    try:
                        connection.close()
                    except (pika.exceptions.AMQPError, OSError):
                        logger.exception("Failed to close RabbitMQ connection.")

            try:
                time.sleep(backoff)
            except KeyboardInterrupt:
                logger.info("Stopping invoice status consumer.")
                return
            backoff = min(backoff * 2, 30)
