from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from vendors.models import Vendor

from .forms import InvoiceUploadForm
from .models import Invoice
from .upload_service import (
    DuplicateInvoiceUpload,
    InvoiceQueueUnavailable,
    create_invoice_upload,
)


@login_required
def invoice_list(request):
    invoices = Invoice.objects.filter(vendor__owner=request.user)
    return render(
        request,
        "invoices/invoice_list.html",
        {"invoices": invoices, "vendor_count": Vendor.objects.filter(owner=request.user).count()},
    )


@login_required
def invoice_upload(request):
    if request.method == "POST":
        form = InvoiceUploadForm(request.POST, request.FILES, owner=request.user)
        if form.is_valid():
            try:
                create_invoice_upload(
                    request.user,
                    form.cleaned_data["vendor"],
                    form.cleaned_data["file"],
                )
            except DuplicateInvoiceUpload:
                messages.error(request, "This exact invoice file was already uploaded.")
                return redirect("invoice-list")
            except InvoiceQueueUnavailable:
                messages.error(request, "RabbitMQ is unavailable; the invoice was not saved. Please try again.")
                return redirect("invoice-list")
            messages.success(request, "Invoice uploaded and queued for processing.")
            return redirect("invoice-list")
    else:
        form = InvoiceUploadForm(owner=request.user)
    return render(request, "invoices/invoice_upload.html", {"form": form})
