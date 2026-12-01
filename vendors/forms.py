from django import forms

from .models import Vendor


class VendorForm(forms.ModelForm):
    class Meta:
        model = Vendor
        fields = ("name", "tax_id", "email", "alert_threshold_pct")
