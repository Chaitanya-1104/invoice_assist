from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction

from .models import AnomalyAlert, CatalogItem, Invoice, InvoiceLineItem

_CENT = Decimal("0.01")
_MONEY_TOLERANCE = Decimal("0.01")


def _normalize_name(value):
    return " ".join(value.casefold().split())


def _alert(alert_key, alert_type, details, line_item=None, expected=None, actual=None):
    return {
        "alert_key": alert_key,
        "alert_type": alert_type,
        "details": details,
        "line_item": line_item,
        "expected_value": expected,
        "actual_value": actual,
    }


@transaction.atomic
def audit_invoice(invoice):
    vendor = invoice.vendor
    catalog_items = {}
    ambiguous_names = set()
    catalog_query = (
        CatalogItem.objects.select_for_update()
        .filter(vendor_id=invoice.vendor_id)
        .order_by("pk")
    )
    for item in catalog_query:
        normalized_name = _normalize_name(item.item_name)
        if normalized_name in catalog_items:
            ambiguous_names.add(normalized_name)
        else:
            catalog_items[normalized_name] = item
    for ambiguous_name in ambiguous_names:
        catalog_items.pop(ambiguous_name)

    findings = []
    line_items = list(invoice.line_items.all())
    matched_line_items = []

    for line_item in line_items:
        catalog_item = catalog_items.get(_normalize_name(line_item.raw_description))
        if catalog_item is None:
            findings.append(
                _alert(
                    f"unmatched-item:{line_item.line_number}",
                    AnomalyAlert.AlertType.UNMATCHED_ITEM,
                    f"No approved catalog item matches '{line_item.raw_description}'.",
                    line_item=line_item,
                    actual=line_item.unit_price,
                )
            )
        else:
            line_item.catalog_item = catalog_item
            matched_line_items.append(line_item)
            if not invoice.currency or catalog_item.currency != invoice.currency:
                findings.append(
                    _alert(
                        f"baseline-unavailable:{line_item.line_number}",
                        AnomalyAlert.AlertType.BASELINE_UNAVAILABLE,
                        "The invoice currency does not match the catalog baseline currency.",
                        line_item=line_item,
                        expected=catalog_item.last_approved_price,
                        actual=line_item.unit_price,
                    )
                )
            else:
                threshold = Decimal("1") + vendor.alert_threshold_pct / Decimal("100")
                allowed_price = catalog_item.last_approved_price * threshold
                if line_item.unit_price > allowed_price:
                    increase_pct = (
                        (line_item.unit_price - catalog_item.last_approved_price)
                        / catalog_item.last_approved_price
                        * Decimal("100")
                    ).quantize(_CENT, rounding=ROUND_HALF_UP)
                    findings.append(
                        _alert(
                            f"price-hike:{line_item.line_number}",
                            AnomalyAlert.AlertType.PRICE_HIKE,
                            f"Unit price increased by {increase_pct}% from the last approved price.",
                            line_item=line_item,
                            expected=catalog_item.last_approved_price,
                            actual=line_item.unit_price,
                        )
                    )

    if matched_line_items:
        InvoiceLineItem.objects.bulk_update(matched_line_items, ["catalog_item"])

        expected_line_total = (
            line_item.quantity * line_item.unit_price + line_item.tax_amount
        ).quantize(_CENT, rounding=ROUND_HALF_UP)
        if abs(expected_line_total - line_item.total_price) > _MONEY_TOLERANCE:
            findings.append(
                _alert(
                    f"line-math:{line_item.line_number}",
                    AnomalyAlert.AlertType.MATH_MISMATCH,
                    "Quantity, unit price, and tax do not match the extracted line total.",
                    line_item=line_item,
                    expected=expected_line_total,
                    actual=line_item.total_price,
                )
            )

    expected_invoice_total = sum((item.total_price for item in line_items), Decimal("0.00"))
    if (
        invoice.total_amount is not None
        and abs(expected_invoice_total - invoice.total_amount) > _MONEY_TOLERANCE
    ):
        findings.append(
            _alert(
                "invoice-math:total",
                AnomalyAlert.AlertType.MATH_MISMATCH,
                "The sum of extracted line totals does not match the invoice total.",
                expected=expected_invoice_total,
                actual=invoice.total_amount,
            )
        )

    if invoice.invoice_number:
        previous_invoice = (
            Invoice.objects.filter(
                vendor_id=invoice.vendor_id,
                invoice_number__iexact=invoice.invoice_number,
            )
            .exclude(pk=invoice.pk)
            .order_by("created_at", "pk")
            .first()
        )
        if previous_invoice is not None:
            findings.append(
                _alert(
                    "duplicate:invoice-number",
                    AnomalyAlert.AlertType.DUPLICATE_BILL,
                    f"Invoice number matches invoice {previous_invoice.pk} from this vendor.",
                    expected=previous_invoice.total_amount,
                    actual=invoice.total_amount,
                )
            )

    active_keys = {finding["alert_key"] for finding in findings}
    stale_alerts = AnomalyAlert.objects.filter(invoice=invoice, is_resolved=False)
    if active_keys:
        stale_alerts = stale_alerts.exclude(alert_key__in=active_keys)
    stale_alerts.delete()

    for finding in findings:
        alert_key = finding.pop("alert_key")
        AnomalyAlert.objects.update_or_create(
            invoice=invoice,
            alert_key=alert_key,
            defaults=finding,
        )

    invoice.status = (
        Invoice.Status.FLAGGED
        if AnomalyAlert.objects.filter(invoice=invoice, is_resolved=False).exists()
        else Invoice.Status.EXTRACTED
    )
    invoice.save(update_fields=["status"])
