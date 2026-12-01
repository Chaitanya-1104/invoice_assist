import json
import logging
import re
import time
from decimal import Decimal, InvalidOperation

import pika
from django.db import DatabaseError, transaction

from .audit import audit_invoice
from .events import EXTRACTION_RESULTS_QUEUE, declare_topology
from .models import Invoice, InvoiceLineItem

logger = logging.getLogger(__name__)
_DECIMAL_RE = re.compile(r"^\d+(?:\.\d+)?$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_HASH_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_MAX_LINE_ITEMS = 1000


def _decimal(value, name, decimal_places, integer_digits, allow_zero=True):
    if not isinstance(value, str) or not _DECIMAL_RE.fullmatch(value):
        raise ValueError(f"{name} must be a non-negative decimal string.")
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise ValueError(f"{name} is not a valid decimal.") from error
    if not parsed.is_finite() or parsed.as_tuple().exponent < -decimal_places:
        raise ValueError(f"{name} has too many decimal places.")
    significant_integer_digits = max(len(parsed.as_tuple().digits) + parsed.as_tuple().exponent, 0)
    if significant_integer_digits > integer_digits:
        raise ValueError(f"{name} is too large.")
    if not allow_zero and parsed <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return parsed


def _parse_event(body):
    event = json.loads(body)
    if not isinstance(event, dict) or event.get("event_type") != "invoice.extracted":
        raise ValueError("Unsupported extraction event.")
    invoice_id = event.get("invoice_id")
    if isinstance(invoice_id, bool) or not isinstance(invoice_id, int) or invoice_id <= 0:
        raise ValueError("invoice_id must be a positive integer.")
    file_hash = event.get("file_hash")
    if not isinstance(file_hash, str) or not _HASH_RE.fullmatch(file_hash):
        raise ValueError("file_hash must be a SHA-256 hex string.")

    raw_items = event.get("items")
    if not isinstance(raw_items, list) or len(raw_items) > _MAX_LINE_ITEMS:
        raise ValueError(f"items must be a list containing at most {_MAX_LINE_ITEMS} entries.")

    items = []
    for line_number, raw_item in enumerate(raw_items, start=1):
        if not isinstance(raw_item, dict):
            raise ValueError("Each extracted item must be an object.")
        description = raw_item.get("description")
        if not isinstance(description, str) or not description.strip() or len(description) > 500:
            raise ValueError("Each item description must contain 1 to 500 characters.")
        items.append(
            InvoiceLineItem(
                line_number=line_number,
                raw_description=description.strip(),
                quantity=_decimal(raw_item.get("quantity"), "quantity", 3, 9, allow_zero=False),
                unit_price=_decimal(raw_item.get("unit_price"), "unit_price", 2, 10),
                tax_amount=_decimal(raw_item.get("tax_amount"), "tax_amount", 2, 10),
                total_price=_decimal(raw_item.get("total_price"), "total_price", 2, 10),
            )
        )

    total_amount = event.get("total_amount")
    if total_amount is not None:
        total_amount = _decimal(total_amount, "total_amount", 2, 10)
    currency = event.get("currency")
    if currency is not None and (not isinstance(currency, str) or not _CURRENCY_RE.fullmatch(currency)):
        raise ValueError("currency must be a three-letter uppercase code or null.")
    invoice_number = event.get("invoice_number")
    if invoice_number is not None and (not isinstance(invoice_number, str) or len(invoice_number) > 100):
        raise ValueError("invoice_number must be a string of at most 100 characters or null.")
    invoice_number = " ".join((invoice_number or "").split())
    return invoice_id, file_hash, items, total_amount, currency or "", invoice_number


def handle_extraction_message(channel, method, properties, body):
    try:
        invoice_id, file_hash, items, total_amount, currency, invoice_number = _parse_event(body)
        with transaction.atomic():
            invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
            if invoice.file_hash != file_hash:
                raise ValueError("Event file hash does not match the invoice record.")
            final_statuses = {
                Invoice.Status.EXTRACTED,
                Invoice.Status.FLAGGED,
                Invoice.Status.APPROVED,
            }
            if invoice.status not in final_statuses:
                if invoice.status not in {
                    Invoice.Status.PENDING,
                    Invoice.Status.PROCESSING,
                    Invoice.Status.FAILED,
                }:
                    raise ValueError("Invoice is not in a state that accepts extraction results.")

                InvoiceLineItem.objects.filter(invoice=invoice).delete()
                for item in items:
                    item.invoice = invoice
                InvoiceLineItem.objects.bulk_create(items)
                invoice.total_amount = total_amount
                invoice.currency = currency
                invoice.invoice_number = invoice_number
                invoice.status = Invoice.Status.EXTRACTED
                invoice.save(update_fields=["total_amount", "currency", "invoice_number", "status"])
                audit_invoice(invoice)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
        logger.error("Discarding invalid invoice extraction event: %s", error)
        channel.basic_reject(delivery_tag=method.delivery_tag, requeue=False)
        return
    except Invoice.DoesNotExist:
        logger.warning("Discarding extraction event for missing invoice.")
        channel.basic_ack(delivery_tag=method.delivery_tag)
        return
    except (DatabaseError, OSError, pika.exceptions.AMQPError):
        logger.exception("Temporary failure while applying invoice extraction event.")
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
        return

    channel.basic_ack(delivery_tag=method.delivery_tag)


class InvoiceExtractionConsumer:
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
                    queue=EXTRACTION_RESULTS_QUEUE,
                    on_message_callback=handle_extraction_message,
                )
                logger.info("Waiting for invoice.extracted events.")
                channel.start_consuming()
                logger.warning("Invoice extraction consumer stopped; reconnecting.")
            except KeyboardInterrupt:
                logger.info("Stopping invoice extraction consumer.")
                return
            except (pika.exceptions.AMQPError, OSError):
                logger.exception("Invoice extraction consumer failed; reconnecting in %s seconds.", backoff)
            finally:
                if connection is not None and connection.is_open:
                    try:
                        connection.close()
                    except (pika.exceptions.AMQPError, OSError):
                        logger.exception("Failed to close RabbitMQ connection.")

            try:
                time.sleep(backoff)
            except KeyboardInterrupt:
                logger.info("Stopping invoice extraction consumer.")
                return
            backoff = min(backoff * 2, 30)
