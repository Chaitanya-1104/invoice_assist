from django.conf import settings
from django.core.management.base import BaseCommand

from invoices.status_consumer import InvoiceStatusConsumer


class Command(BaseCommand):
    help = "Consume invoice verification results and update invoice status."

    def handle(self, *args, **options):
        self.stdout.write("Waiting for invoice verification results. Press Ctrl+C to stop.")
        InvoiceStatusConsumer(settings.RABBITMQ_URL).run()
