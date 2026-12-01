from django.contrib import admin
from django.contrib import messages
from django.core.exceptions import ValidationError

from .approval import approve_invoice
from .models import AnomalyAlert, CatalogItem, Invoice, InvoiceLineItem, PaymentSchedule
from .payments import cancel_payment_schedule


class InvoiceLineItemInline(admin.TabularInline):
    model = InvoiceLineItem
    fields = (
        "line_number",
        "catalog_item",
        "raw_description",
        "quantity",
        "unit_price",
        "tax_amount",
        "total_price",
    )
    readonly_fields = fields
    can_delete = False
    extra = 0
    max_num = 0

    def has_add_permission(self, request, obj=None):
        return False


class AnomalyAlertInline(admin.TabularInline):
    model = AnomalyAlert
    fields = ("alert_type", "line_item", "expected_value", "actual_value", "details", "is_resolved")
    readonly_fields = ("alert_type", "line_item", "expected_value", "actual_value", "details")
    extra = 0
    can_delete = False


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ("id", "vendor", "invoice_number", "status", "total_amount", "created_at")
    list_filter = ("status", "vendor")
    readonly_fields = ("status", "approved_by", "approved_at")
    inlines = (InvoiceLineItemInline, AnomalyAlertInline)
    actions = ("approve_selected_invoices",)

    @admin.action(description="Approve selected invoices")
    def approve_selected_invoices(self, request, queryset):
        approved_count = 0
        failures = []
        for invoice in queryset:
            try:
                approve_invoice(invoice.pk, request.user)
            except ValidationError as error:
                failures.append(f"Invoice {invoice.pk}: {'; '.join(error.messages)}")
            else:
                approved_count += 1

        if approved_count:
            self.message_user(
                request,
                f"Approved {approved_count} invoice(s).",
                level=messages.SUCCESS,
            )
        for failure in failures:
            self.message_user(request, failure, level=messages.ERROR)


@admin.register(CatalogItem)
class CatalogItemAdmin(admin.ModelAdmin):
    list_display = (
        "item_name",
        "vendor",
        "sku",
        "currency",
        "last_approved_price",
        "average_price",
        "updated_at",
    )
    list_filter = ("vendor", "currency")
    search_fields = ("item_name", "sku", "vendor__name")


@admin.register(AnomalyAlert)
class AnomalyAlertAdmin(admin.ModelAdmin):
    list_display = ("invoice", "alert_type", "line_item", "is_resolved", "created_at")
    list_filter = ("alert_type", "is_resolved")
    search_fields = ("invoice__invoice_number", "details")


@admin.register(PaymentSchedule)
class PaymentScheduleAdmin(admin.ModelAdmin):
    list_display = ("invoice", "scheduled_for", "amount", "currency", "status", "created_by")
    list_filter = ("status", "scheduled_for")
    readonly_fields = (
        "invoice",
        "scheduled_for",
        "amount",
        "currency",
        "status",
        "created_by",
        "updated_by",
        "cancelled_at",
        "created_at",
        "updated_at",
    )
    actions = ("cancel_selected_schedules",)

    @admin.action(description="Cancel selected scheduled payments")
    def cancel_selected_schedules(self, request, queryset):
        cancelled_count = 0
        failures = []
        for schedule in queryset:
            try:
                cancel_payment_schedule(schedule.pk, request.user)
            except ValidationError as error:
                failures.append(f"Schedule {schedule.pk}: {'; '.join(error.messages)}")
            else:
                cancelled_count += 1

        if cancelled_count:
            self.message_user(
                request,
                f"Cancelled {cancelled_count} payment schedule(s).",
                level=messages.SUCCESS,
            )
        for failure in failures:
            self.message_user(request, failure, level=messages.ERROR)
