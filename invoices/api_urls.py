from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework.authtoken.views import obtain_auth_token

from .api_views import (
    AnomalyAlertViewSet,
    CatalogItemViewSet,
    EmailInvoiceWebhook,
    InvoiceLineItemViewSet,
    InvoiceViewSet,
    PaymentScheduleViewSet,
    VendorViewSet,
)

router = DefaultRouter()
router.register("vendors", VendorViewSet, basename="api-vendor")
router.register("catalog-items", CatalogItemViewSet, basename="api-catalog-item")
router.register("invoices", InvoiceViewSet, basename="api-invoice")
router.register("invoice-line-items", InvoiceLineItemViewSet, basename="api-invoice-line-item")
router.register("anomaly-alerts", AnomalyAlertViewSet, basename="api-anomaly-alert")
router.register("payment-schedules", PaymentScheduleViewSet, basename="api-payment-schedule")

urlpatterns = [
    path("auth/token/", obtain_auth_token, name="api-token-auth"),
    path("intake/email/", EmailInvoiceWebhook.as_view(), name="email-invoice-webhook"),
    path("", include(router.urls)),
]
