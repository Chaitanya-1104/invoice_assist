from django.conf import settings
from django.core.management.base import BaseCommand

from invoices.extraction_consumer import InvoiceExtractionConsumer


class Command(BaseCommand):
    help = "Consume extracted invoice data and persist Django-owned line items."

    def handle(self, *args, **options):
        self.stdout.write("Waiting for extracted invoice data. Press Ctrl+C to stop.")
        InvoiceExtractionConsumer(settings.RABBITMQ_URL).run()
