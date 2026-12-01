from rest_framework import serializers

from vendors.models import Vendor

from .models import (
    AnomalyAlert,
    CatalogItem,
    Invoice,
    InvoiceLineItem,
    PaymentSchedule,
)


class VendorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Vendor
        fields = ("id", "name", "tax_id", "email", "alert_threshold_pct", "owner", "created_at")
        read_only_fields = ("id", "owner", "created_at")


class CatalogItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = CatalogItem
        fields = (
            "id",
            "vendor",
            "item_name",
            "sku",
            "currency",
            "last_approved_price",
            "average_price",
            "updated_at",
        )
        read_only_fields = ("id", "average_price", "updated_at")

    def validate_vendor(self, vendor):
        request = self.context.get("request")
        if request and not request.user.is_staff and vendor.owner_id != request.user.pk:
            raise serializers.ValidationError("The vendor does not belong to this user.")
        return vendor


class InvoiceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Invoice
        fields = (
            "id",
            "vendor",
            "invoice_number",
            "status",
            "total_amount",
            "currency",
            "file_hash",
            "approved_at",
            "approved_by",
            "created_at",
        )
        read_only_fields = fields


class InvoiceUploadSerializer(serializers.Serializer):
    vendor = serializers.PrimaryKeyRelatedField(queryset=Vendor.objects.all())
    file = serializers.FileField()


class InvoiceLineItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = InvoiceLineItem
        fields = (
            "id",
            "invoice",
            "line_number",
            "catalog_item",
            "raw_description",
            "quantity",
            "unit_price",
            "tax_amount",
            "total_price",
        )
        read_only_fields = fields


class AnomalyAlertSerializer(serializers.ModelSerializer):
    class Meta:
        model = AnomalyAlert
        fields = (
            "id",
            "invoice",
            "line_item",
            "alert_key",
            "alert_type",
            "expected_value",
            "actual_value",
            "details",
            "is_resolved",
            "created_at",
        )
        read_only_fields = fields


class PaymentScheduleSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentSchedule
        fields = (
            "id",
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
        read_only_fields = fields


class PaymentScheduleCreateSerializer(serializers.Serializer):
    invoice = serializers.PrimaryKeyRelatedField(queryset=Invoice.objects.all())
    scheduled_for = serializers.DateField()

    def validate_invoice(self, invoice):
        request = self.context.get("request")
        if request and not request.user.is_staff and invoice.vendor.owner_id != request.user.pk:
            raise serializers.ValidationError("The invoice does not belong to this user.")
        return invoice
