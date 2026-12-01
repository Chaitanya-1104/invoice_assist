import json
import logging
import re
import time

import pika
from kombu.exceptions import OperationalError

from .celery_app import app
from .config import EXTRACTION_QUEUE, RABBITMQ_URL, TASK_QUEUE
from .events import declare_topology

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
_HASH_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def handle_message(channel, method, properties, body):
    try:
        event = json.loads(body)
        if not isinstance(event, dict) or event.get("event_type") != "invoice.verified":
            raise ValueError("Unsupported extraction event.")
        if not isinstance(event.get("event_id"), str) or not event["event_id"]:
            raise ValueError("event_id is required.")
        for field in ("invoice_id", "vendor_id"):
            if isinstance(event.get(field), bool) or not isinstance(event.get(field), int) or event[field] <= 0:
                raise ValueError(f"{field} must be a positive integer.")
        if not isinstance(event.get("file_name"), str) or not event["file_name"]:
            raise ValueError("file_name is required.")
        file_hash = event.get("file_hash")
        if not isinstance(file_hash, str) or not _HASH_RE.fullmatch(file_hash):
            raise ValueError("file_hash must be a SHA-256 hex string.")
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
        logger.error("Discarding invalid invoice extraction event: %s", error)
        channel.basic_reject(delivery_tag=method.delivery_tag, requeue=False)
        return

    try:
        app.send_task(
            "ai_extractor.tasks.extract_invoice",
            args=[event],
            queue=TASK_QUEUE,
            task_id=event["event_id"],
        )
    except (OperationalError, OSError, pika.exceptions.AMQPError):
        logger.exception("Could not enqueue extraction task; message will be retried.")
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
        return
    channel.basic_ack(delivery_tag=method.delivery_tag)


def run():
    backoff = 1
    while True:
        connection = None
        try:
            connection = pika.BlockingConnection(pika.URLParameters(RABBITMQ_URL))
            channel = connection.channel()
            declare_topology(channel)
            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue=EXTRACTION_QUEUE, on_message_callback=handle_message)
            logger.info("Waiting for invoice.verified events.")
            channel.start_consuming()
            logger.warning("Extraction event listener stopped; reconnecting.")
        except KeyboardInterrupt:
            logger.info("Stopping extraction event listener.")
            return
        except (OperationalError, OSError, pika.exceptions.AMQPError):
            logger.exception("Extraction event listener failed; reconnecting in %s seconds.", backoff)
        finally:
            if connection is not None and connection.is_open:
                try:
                    connection.close()
                except (pika.exceptions.AMQPError, OSError):
                    logger.exception("Failed to close RabbitMQ connection.")

        try:
            time.sleep(backoff)
        except KeyboardInterrupt:
            logger.info("Stopping extraction event listener.")
            return
        backoff = min(backoff * 2, 30)


if __name__ == "__main__":
    run()
