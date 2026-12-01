from django.contrib import admin

from .models import Vendor


@admin.register(Vendor)
class VendorAdmin(admin.ModelAdmin):
    list_display = ("name", "owner", "tax_id", "alert_threshold_pct")
    search_fields = ("name", "tax_id", "email")
