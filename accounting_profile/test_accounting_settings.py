from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from accounting.models import Account
from accounting_imports.posting_views import default_mapping
from .models import AccountingSettings

class AccountingSettingsTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user(username="settings_staff",is_staff=True))
    def test_defaults_and_cash_only(self):
        clear=Account.objects.create(number="1030",name="Payments to Deposit",account_type="asset")
        url=reverse("accounting:accounting_settings")
        self.assertEqual(default_mapping()["stripe_clearing"],clear.pk)
        self.assertEqual(default_mapping()["woo_clearing"],clear.pk)
        data={"working_year":2027,"accounting_method":"cash","stripe_clearing":clear.pk,"woo_clearing":clear.pk}
        self.assertEqual(self.client.post(url,data).status_code,302)
        self.assertEqual(AccountingSettings.objects.get().working_year,2027)
        self.assertEqual(self.client.post(url,{**data,"accounting_method":"accrual"}).status_code,200)
        self.assertEqual(AccountingSettings.objects.get().accounting_method,"cash")
