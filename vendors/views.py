from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from .forms import VendorForm
from .models import Vendor


@login_required
def vendor_list(request):
    vendors = Vendor.objects.filter(owner=request.user)
    return render(request, "vendors/vendor_list.html", {"vendors": vendors})


@login_required
def vendor_create(request):
    if request.method == "POST":
        form = VendorForm(request.POST)
        if form.is_valid():
            vendor = form.save(commit=False)
            vendor.owner = request.user
            vendor.save()
            messages.success(request, "Vendor added.")
            return redirect("vendor-list")
    else:
        form = VendorForm()
    return render(request, "vendors/vendor_form.html", {"form": form})
