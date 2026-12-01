from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Avg
from django.utils import timezone

from .models import CatalogItem, Invoice, InvoiceLineItem

_CENT = Decimal("0.01")


@transaction.atomic
def approve_invoice(invoice_id, approved_by):
    if not getattr(approved_by, "is_authenticated", False):
        raise ValidationError("An authenticated user is required to approve an invoice.")

    invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
    if not (approved_by.is_staff or invoice.vendor.owner_id == approved_by.pk):
        raise ValidationError("Only the invoice owner or a staff user can approve this invoice.")
    if invoice.status == Invoice.Status.APPROVED:
        return invoice
    if invoice.status not in {Invoice.Status.EXTRACTED, Invoice.Status.FLAGGED}:
        raise ValidationError("Only extracted or flagged invoices can be approved.")
    if invoice.anomaly_alerts.filter(is_resolved=False).exists():
        raise ValidationError("Resolve all anomaly alerts before approving this invoice.")
    if not invoice.line_items.exists():
        raise ValidationError("An invoice must have extracted line items before approval.")

    current_prices = dict(
        invoice.line_items.filter(
            catalog_item__isnull=False,
            catalog_item__currency=invoice.currency,
        )
        .values("catalog_item_id")
        .annotate(last_price=Avg("unit_price"))
        .values_list("catalog_item_id", "last_price")
    )
    invoice.status = Invoice.Status.APPROVED
    invoice.approved_by = approved_by
    invoice.approved_at = timezone.now()
    invoice.save(update_fields=["status", "approved_by", "approved_at"])

    catalog_items = list(
        CatalogItem.objects.select_for_update().filter(pk__in=current_prices).order_by("pk")
    )
    approved_averages = dict(
        InvoiceLineItem.objects.filter(
            catalog_item_id__in=current_prices,
            invoice__status=Invoice.Status.APPROVED,
        )
        .values("catalog_item_id")
        .annotate(average_price=Avg("unit_price"))
        .values_list("catalog_item_id", "average_price")
    )
    for catalog_item in catalog_items:
        catalog_item.last_approved_price = current_prices[catalog_item.pk].quantize(
            _CENT,
            rounding=ROUND_HALF_UP,
        )
        catalog_item.average_price = approved_averages[catalog_item.pk].quantize(
            _CENT,
            rounding=ROUND_HALF_UP,
        )
        catalog_item.save(
            update_fields=["last_approved_price", "average_price", "updated_at"]
        )

    return invoice
