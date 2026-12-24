from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from .models import Vendor,Customer

class QuickContactTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user(username="contactstaff",is_staff=True))

    def test_vendor_create_and_duplicate(self):
        url=reverse("accounting:quick_contact",args=["vendor"])
        self.assertEqual(self.client.get(url).status_code,200)
        data={"name":"Paper shop","email":"shop@example.com","is_active":"on"}
        response=self.client.post(url,data)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()["id"],Vendor.objects.get().pk)
        self.assertEqual(self.client.post(url,data).status_code,422)
        self.assertEqual(Vendor.objects.count(),1)

    def test_customer_create_and_email_duplicate(self):
        url=reverse("accounting:quick_contact",args=["customer"])
        data={"name":"Art buyer","kind":"person","email":"buyer@example.com","is_active":"on"}
        self.assertEqual(self.client.post(url,data).status_code,200)
        self.assertEqual(self.client.post(url,{**data,"name":"Other name"}).status_code,422)
        self.assertEqual(Customer.objects.count(),1)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code,302)
