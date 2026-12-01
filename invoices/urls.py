from django.urls import path

from . import views

urlpatterns = [
    path("", views.invoice_list, name="invoice-list"),
    path("upload/", views.invoice_upload, name="invoice-upload"),
]
