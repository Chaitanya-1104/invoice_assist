from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.db.models.functions import Lower

from vendors.models import Vendor


class Invoice(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PROCESSING = "PROCESSING", "Processing"
        EXTRACTED = "EXTRACTED", "Extracted"
        FLAGGED = "FLAGGED", "Flagged"
        APPROVED = "APPROVED", "Approved"
        FAILED = "FAILED", "Failed"

    vendor = models.ForeignKey(Vendor, on_delete=models.PROTECT, related_name="invoices")
    file = models.FileField(upload_to="invoices/%Y/%m/")
    file_hash = models.CharField(max_length=64, blank=True, db_index=True)
    invoice_number = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="approved_invoices",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["vendor", "file_hash"],
                condition=~models.Q(file_hash=""),
                name="unique_vendor_invoice_file_hash",
            ),
        ]

    def __str__(self):
        return f"Invoice {self.pk} - {self.vendor.name}"


class CatalogItem(models.Model):
    vendor = models.ForeignKey(Vendor, on_delete=models.CASCADE, related_name="catalog_items")
    item_name = models.CharField(max_length=255)
    sku = models.CharField(max_length=100, blank=True)
    currency = models.CharField(
        max_length=3,
        validators=[RegexValidator(r"^[A-Z]{3}$", "Enter a three-letter uppercase currency code.")],
    )
    last_approved_price = models.DecimalField(max_digits=12, decimal_places=2)
    average_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["item_name"]
        constraints = [
            models.UniqueConstraint(
                Lower("item_name"),
                "vendor",
                name="unique_vendor_catalog_item_name_ci",
            ),
            models.CheckConstraint(
                condition=models.Q(last_approved_price__gt=0),
                name="catalog_last_approved_price_positive",
            ),
        ]

    def __str__(self):
        return f"{self.vendor.name}: {self.item_name}"

class InvoiceLineItem(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="line_items")
    catalog_item = models.ForeignKey(
        CatalogItem,
        on_delete=models.SET_NULL,
        related_name="invoice_line_items",
        null=True,
        blank=True,
    )
    line_number = models.PositiveIntegerField()
    raw_description = models.CharField(max_length=500)
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_price = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["line_number"]
        constraints = [
            models.UniqueConstraint(fields=["invoice", "line_number"], name="unique_invoice_line_number"),
        ]

    def __str__(self):
        return f"{self.invoice_id}:{self.line_number} - {self.raw_description}"


class AnomalyAlert(models.Model):
    class AlertType(models.TextChoices):
        PRICE_HIKE = "PRICE_HIKE", "Price hike"
        DUPLICATE_BILL = "DUPLICATE_BILL", "Duplicate bill"
        MATH_MISMATCH = "MATH_MISMATCH", "Math mismatch"
        UNMATCHED_ITEM = "UNMATCHED_ITEM", "Unmatched item"
        BASELINE_UNAVAILABLE = "BASELINE_UNAVAILABLE", "Baseline unavailable"

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="anomaly_alerts")
    line_item = models.ForeignKey(
        InvoiceLineItem,
        on_delete=models.CASCADE,
        related_name="anomaly_alerts",
        null=True,
        blank=True,
    )
    alert_key = models.CharField(max_length=120)
    alert_type = models.CharField(max_length=32, choices=AlertType.choices)
    expected_value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    actual_value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    details = models.TextField(blank=True)
    is_resolved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(fields=["invoice", "alert_key"], name="unique_invoice_alert_key"),
        ]

    def __str__(self):
        return f"{self.get_alert_type_display()} for invoice {self.invoice_id}"


class PaymentSchedule(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        CANCELLED = "CANCELLED", "Cancelled"
        PAID = "PAID", "Paid"
        FAILED = "FAILED", "Failed"

    invoice = models.OneToOneField(
        Invoice,
        on_delete=models.PROTECT,
        related_name="payment_schedule",
    )
    scheduled_for = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(
        max_length=3,
        validators=[RegexValidator(r"^[A-Z]{3}$", "Enter a three-letter uppercase currency code.")],
    )
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.SCHEDULED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="created_payment_schedules",
        null=True,
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="updated_payment_schedules",
        null=True,
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["scheduled_for", "created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="payment_schedule_amount_positive"),
        ]

    def __str__(self):
        return f"Payment for invoice {self.invoice_id} on {self.scheduled_for}"
