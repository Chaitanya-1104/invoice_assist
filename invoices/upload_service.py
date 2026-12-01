import hashlib
import logging

import pika
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from .events import invoice_event, publish_event
from .models import Invoice

logger = logging.getLogger(__name__)


class DuplicateInvoiceUpload(Exception):
    pass


class InvoiceQueueUnavailable(Exception):
    pass


def create_invoice_upload(owner, vendor, uploaded_file):
    if vendor.owner_id != owner.pk:
        raise ValidationError("The selected vendor does not belong to this user.")

    digest = hashlib.sha256()
    for chunk in uploaded_file.chunks():
        digest.update(chunk)
    file_hash = digest.hexdigest()
    uploaded_file.seek(0)

    if Invoice.objects.filter(vendor=vendor, file_hash=file_hash).exists():
        raise DuplicateInvoiceUpload

    invoice = Invoice(vendor=vendor, file=uploaded_file, file_hash=file_hash)
    try:
        with transaction.atomic():
            invoice.save()
    except IntegrityError:
        if Invoice.objects.filter(vendor=vendor, file_hash=file_hash).exists():
            if invoice.file.name:
                invoice.file.delete(save=False)
            raise DuplicateInvoiceUpload
        raise

    try:
        publish_event("invoice.uploaded", invoice_event("invoice.uploaded", invoice))
    except (pika.exceptions.AMQPError, OSError) as error:
        logger.exception("Failed to publish invoice.uploaded for invoice %s.", invoice.pk)
        invoice.file.delete(save=False)
        invoice.delete()
        raise InvoiceQueueUnavailable from error
    return invoice
