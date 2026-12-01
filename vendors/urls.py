from django.urls import path

from . import views

urlpatterns = [
    path("", views.vendor_list, name="vendor-list"),
    path("new/", views.vendor_create, name="vendor-create"),
]
