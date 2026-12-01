import logging
import mimetypes
import re
from pathlib import PurePosixPath

import boto3
from botocore.exceptions import ConnectionClosedError, EndpointConnectionError, ReadTimeoutError
from celery import Task, shared_task
from openai import APIConnectionError, APITimeoutError, InternalServerError, RateLimitError
import pika

from .config import (
    AI_MAX_FILE_BYTES,
    MINIO_ACCESS_KEY,
    MINIO_BUCKET,
    MINIO_ENDPOINT_URL,
    MINIO_SECRET_KEY,
)
from .events import publish_event
from .provider import extract_document

logger = logging.getLogger(__name__)
_HASH_RE = re.compile(r"^[0-9a-fA-F]{64}$")
TRANSIENT_ERRORS = (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    RateLimitError,
    pika.exceptions.AMQPError,
    OSError,
    ConnectionClosedError,
    EndpointConnectionError,
    ReadTimeoutError,
)


def _validate_invoice_event(event):
    if not isinstance(event, dict) or event.get("event_type") != "invoice.verified":
        raise ValueError("Expected an invoice.verified event.")
    for field in ("invoice_id", "vendor_id"):
        if isinstance(event.get(field), bool) or not isinstance(event.get(field), int) or event[field] <= 0:
            raise ValueError(f"{field} must be a positive integer.")
    for field in ("file_name", "event_id"):
        if not isinstance(event.get(field), str) or not event[field]:
            raise ValueError(f"{field} is required.")
    if not isinstance(event.get("file_hash"), str) or not _HASH_RE.fullmatch(event["file_hash"]):
        raise ValueError("file_hash must be a SHA-256 hex string.")
    return event


def _download_document(file_key):
    client = boto3.client(
        "s3",
        endpoint_url=MINIO_ENDPOINT_URL,
        aws_access_key_id=MINIO_ACCESS_KEY,
        aws_secret_access_key=MINIO_SECRET_KEY,
        region_name="us-east-1",
    )
    metadata = client.head_object(Bucket=MINIO_BUCKET, Key=file_key)
    size = metadata.get("ContentLength", 0)
    if not size or size > AI_MAX_FILE_BYTES:
        raise ValueError(f"Invoice document size must be between 1 and {AI_MAX_FILE_BYTES} bytes.")
    content_type = metadata.get("ContentType", "").split(";", 1)[0].strip().lower()
    if content_type not in {"application/pdf", "image/jpeg", "image/png"}:
        content_type = mimetypes.guess_type(file_key)[0]
    if content_type not in {"application/pdf", "image/jpeg", "image/png"}:
        raise ValueError("Invoice document has an unsupported MIME type.")

    response = client.get_object(Bucket=MINIO_BUCKET, Key=file_key)
    try:
        document = response["Body"].read(AI_MAX_FILE_BYTES + 1)
    finally:
        response["Body"].close()
    if not document or len(document) > AI_MAX_FILE_BYTES:
        raise ValueError("Invoice document is empty or exceeds the configured size limit.")
    return document, content_type


class ExtractionTask(Task):
    def on_failure(self, exc, task_id, args, kwargs, einfo):
        event = args[0] if args and isinstance(args[0], dict) else None
        if event is None:
            logger.error("Could not publish extraction failure: task had no source event.")
            return
        try:
            publish_event(
                "invoice.extraction_failed",
                event,
                reason=type(exc).__name__,
            )
        except (pika.exceptions.AMQPError, OSError) as publish_error:
            logger.exception("Could not publish terminal extraction failure for invoice %s.", event.get("invoice_id"))
            logger.error("Failure event publisher error: %s", type(publish_error).__name__)


@shared_task(
    bind=True,
    base=ExtractionTask,
    name="ai_extractor.tasks.extract_invoice",
    autoretry_for=TRANSIENT_ERRORS,
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    max_retries=5,
)
def extract_invoice(self, event):
    event = _validate_invoice_event(event)
    document, mime_type = _download_document(event["file_name"])
    extraction = extract_document(
        document,
        mime_type,
        PurePosixPath(event["file_name"]).name,
    )
    publish_event("invoice.extracted", event, extraction=extraction)
    logger.info(
        "Published extracted invoice %s with %s line items.",
        event["invoice_id"],
        len(extraction.items),
    )
