from django.contrib.auth import get_user_model
from django.test import TestCase

from .models import Vendor


class VendorTests(TestCase):
    def test_vendor_belongs_to_owner(self):
        owner = get_user_model().objects.create_user(username="owner", password="test")
        vendor = Vendor.objects.create(owner=owner, name="Fresh Foods")
        self.assertEqual(vendor.owner, owner)
