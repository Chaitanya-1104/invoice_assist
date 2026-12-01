from django import forms

from vendors.models import Vendor

from .models import Invoice


class InvoiceUploadForm(forms.ModelForm):
    class Meta:
        model = Invoice
        fields = ("vendor", "file")

    def __init__(self, *args, owner, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["vendor"].queryset = Vendor.objects.filter(owner=owner)
