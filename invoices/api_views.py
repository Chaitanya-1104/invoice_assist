import hmac

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from vendors.models import Vendor

from .api_serializers import (
    AnomalyAlertSerializer,
    CatalogItemSerializer,
    InvoiceLineItemSerializer,
    InvoiceSerializer,
    InvoiceUploadSerializer,
    PaymentScheduleCreateSerializer,
    PaymentScheduleSerializer,
    VendorSerializer,
)
from .approval import approve_invoice
from .models import AnomalyAlert, CatalogItem, Invoice, InvoiceLineItem, PaymentSchedule
from .payments import cancel_payment_schedule, schedule_payment
from .upload_service import (
    DuplicateInvoiceUpload,
    InvoiceQueueUnavailable,
    create_invoice_upload,
)


def _owned(queryset, request, lookup="vendor__owner"):
    if request.user.is_staff:
        return queryset
    return queryset.filter(**{lookup: request.user})


class VendorViewSet(viewsets.ModelViewSet):
    serializer_class = VendorSerializer

    def get_queryset(self):
        return _owned(Vendor.objects.all(), self.request, lookup="owner")

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)


class CatalogItemViewSet(viewsets.ModelViewSet):
    serializer_class = CatalogItemSerializer

    def get_queryset(self):
        return _owned(CatalogItem.objects.select_related("vendor"), self.request)


class InvoiceViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = InvoiceSerializer

    def get_queryset(self):
        return _owned(
            Invoice.objects.select_related("vendor", "approved_by"),
            self.request,
        )

    @action(
        detail=False,
        methods=["post"],
        parser_classes=[MultiPartParser, FormParser],
        url_path="upload",
    )
    def upload(self, request):
        serializer = InvoiceUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            invoice = create_invoice_upload(
                request.user,
                serializer.validated_data["vendor"],
                serializer.validated_data["file"],
            )
        except DuplicateInvoiceUpload:
            return Response(
                {"detail": "This invoice file was already uploaded for this vendor."},
                status=status.HTTP_409_CONFLICT,
            )
        except InvoiceQueueUnavailable:
            return Response(
                {"detail": "Invoice processing is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except DjangoValidationError as error:
            return Response({"detail": error.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            InvoiceSerializer(invoice, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        invoice = self.get_object()
        try:
            invoice = approve_invoice(invoice.pk, request.user)
        except DjangoValidationError as error:
            return Response({"detail": error.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(InvoiceSerializer(invoice, context={"request": request}).data)


class InvoiceLineItemViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = InvoiceLineItemSerializer

    def get_queryset(self):
        return _owned(
            InvoiceLineItem.objects.select_related("invoice", "catalog_item"),
            self.request,
            lookup="invoice__vendor__owner",
        )


class AnomalyAlertViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AnomalyAlertSerializer

    def get_queryset(self):
        return _owned(
            AnomalyAlert.objects.select_related("invoice", "line_item"),
            self.request,
            lookup="invoice__vendor__owner",
        )

    @action(detail=True, methods=["post"])
    def resolve(self, request, pk=None):
        with transaction.atomic():
            alert = get_object_or_404(
                self.get_queryset().select_related(None).select_for_update(),
                pk=pk,
            )
            if not alert.is_resolved:
                alert.is_resolved = True
                alert.save(update_fields=["is_resolved"])
        return Response(AnomalyAlertSerializer(alert).data)


class PaymentScheduleViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = PaymentScheduleSerializer

    def get_queryset(self):
        return _owned(
            PaymentSchedule.objects.select_related("invoice", "created_by", "updated_by"),
            self.request,
            lookup="invoice__vendor__owner",
        )

    @action(detail=False, methods=["post"])
    def schedule(self, request):
        serializer = PaymentScheduleCreateSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        try:
            schedule = schedule_payment(
                serializer.validated_data["invoice"].pk,
                serializer.validated_data["scheduled_for"],
                request.user,
            )
        except DjangoValidationError as error:
            return Response({"detail": error.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            PaymentScheduleSerializer(schedule, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        schedule = self.get_object()
        try:
            schedule = cancel_payment_schedule(schedule.pk, request.user)
        except DjangoValidationError as error:
            return Response({"detail": error.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(PaymentScheduleSerializer(schedule).data)


class EmailInvoiceWebhook(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        expected_secret = settings.INVOICE_INGESTION_WEBHOOK_SECRET
        provided_secret = request.headers.get("X-Invoice-Webhook-Secret", "")
        if not expected_secret:
            return Response(
                {"detail": "Invoice webhook intake is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if not hmac.compare_digest(provided_secret, expected_secret):
            return Response({"detail": "Invalid webhook credentials."}, status=status.HTTP_403_FORBIDDEN)

        serializer = InvoiceUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vendor = serializer.validated_data["vendor"]
        try:
            invoice = create_invoice_upload(
                vendor.owner,
                vendor,
                serializer.validated_data["file"],
            )
        except DuplicateInvoiceUpload:
            return Response(
                {"detail": "This invoice file was already uploaded for this vendor."},
                status=status.HTTP_409_CONFLICT,
            )
        except InvoiceQueueUnavailable:
            return Response(
                {"detail": "Invoice processing is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(
            InvoiceSerializer(invoice, context={"request": request}).data,
            status=status.HTTP_202_ACCEPTED,
        )
