from unittest.mock import patch
from decimal import Decimal
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from accounting.models import Account,JournalEntry
from .models import ImportRow,PlaidSandboxItem,PlaidSandboxAccount,PlaidSandboxTransaction
from . import plaid_client as api,plaid_service as service
import os

class PlaidSandboxTests(TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,{"PLAID_ENV":"sandbox","PLAID_CLIENT_ID":"test","PLAID_SANDBOX_SECRET":"test","PLAID_TOKEN_ENCRYPTION_KEY":Fernet.generate_key().decode()})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.user=get_user_model().objects.create_user(username="plaidtest",is_staff=True)
        self.client.force_login(self.user)
        self.bank=Account.objects.create(number="1002",name="Checking",account_type="asset")
        self.card=Account.objects.create(number="2003",name="Atmos Visa",account_type="liability")
        self.accounts=[dict(account_id="a",name="Simulated checking",type="depository",subtype="checking",mask="1234",balances={"iso_currency_code":"USD"})]
    def connect(self):
        with patch.object(service,"call",side_effect=[dict(item_id="item-1",access_token="access-sandbox-example"),dict(accounts=self.accounts)]):
            return service.connect("public-sandbox-example",self.user)
    def test_production_disabled(self):
        with patch.dict(os.environ,{"PLAID_ENV":"production"}):
            self.assertFalse(api.configured())
            with self.assertRaises(api.PlaidError):api.call("/accounts/get")
    def test_connection_encrypted_and_single(self):
        item=self.connect()
        self.assertNotIn("access-sandbox-example",item.encrypted_token)
        self.assertEqual(api.decrypt(item.encrypted_token),"access-sandbox-example")
        with self.assertRaises(api.PlaidError):service.connect("public-sandbox-example",self.user)
        self.assertFalse(ImportRow.objects.exists())
        self.assertFalse(JournalEntry.objects.exists())
    def test_mapping_type_and_dropdown(self):
        item=self.connect()
        a=item.accounts.get()
        with self.assertRaises(api.PlaidError):service.map_account(a.pk,self.card.pk)
        service.map_account(a.pk,self.bank.pk)
        a.refresh_from_db()
        self.assertEqual(a.ledger_account_id,self.bank.pk)
        self.assertContains(self.client.get(reverse("accounting:plaid_dashboard")),"Atmos Visa")
        self.assertContains(self.client.get(reverse("accounting:import_inbox")),"Atmos Visa")
    def test_sync_pagination_retry_and_no_ledger(self):
        item=self.connect()
        row=dict(account_id="a",transaction_id="t",date="2026-11-25",name="Example",amount=15.25,iso_currency_code="USD",pending=False)
        page=dict(added=[row],modified=[],removed=[],next_cursor="next",has_more=True)
        last=dict(added=[],modified=[dict(row,amount=16)],removed=[],next_cursor="final",has_more=False)
        with patch.object(service,"call",side_effect=[page,api.PlaidError("TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION"),page,last]) as call:
            service.sync()
            self.assertEqual(call.call_args_list[2].kwargs["cursor"],"")
        item.refresh_from_db()
        self.assertEqual(item.cursor,"final")
        self.assertEqual(PlaidSandboxTransaction.objects.get().amount,Decimal("-16.00"))
        with patch.object(service,"call",return_value=dict(added=[],modified=[],removed=[{"transaction_id":"t"}],next_cursor="removed",has_more=False)):
            service.sync()
        self.assertTrue(PlaidSandboxTransaction.objects.get().removed)
        self.assertFalse(ImportRow.objects.exists())
        self.assertFalse(JournalEntry.objects.exists())
    def test_failed_page_preserves_cursor(self):
        item=self.connect()
        with patch.object(service,"call",side_effect=[dict(added=[],modified=[],removed=[],next_cursor="next",has_more=True),api.PlaidError("NETWORK")]):
            with self.assertRaises(api.PlaidError):service.sync()
        item.refresh_from_db()
        self.assertEqual(item.cursor,"")
        self.assertFalse(PlaidSandboxTransaction.objects.exists())
    def test_staff_and_post_only(self):
        self.assertEqual(self.client.get(reverse("accounting:plaid_link_token")).status_code,405)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("accounting:plaid_dashboard")).status_code,302)

    def test_comparison_is_read_only_and_account_specific(self):
        from datetime import date
        from .models import ImportBatch
        from .plaid_comparison import compare
        item=self.connect()
        a=item.accounts.get()
        service.map_account(a.pk,self.bank.pk)
        a.refresh_from_db()
        batch=ImportBatch.objects.create(account_id=self.bank.pk,filename="test.csv")
        ImportRow.objects.create(batch=batch,account_id=self.bank.pk,transaction_date=date(2026,11,25),description="Example",amount=-15,fingerprint="test",status="excluded")
        t=PlaidSandboxTransaction.objects.create(account=a,external_id="t",date=date(2026,11,25),description="Example",amount=-15,currency="USD")
        result=compare([t])[0]
        self.assertEqual(result["status"],"Exact-looking match — verify")
        self.assertEqual(len(result["matches"]),1)
        t.pending=True
        self.assertEqual(compare([t])[0]["status"],"Pending — wait for settlement")
        self.assertEqual(ImportRow.objects.count(),1)
        self.assertFalse(JournalEntry.objects.exists())

    def test_pending_replacement_and_repeat(self):
        item=self.connect()
        pending=dict(account_id="a",transaction_id="pending",date="2026-11-25",name="Shop",amount=15,iso_currency_code="USD",pending=True)
        posted=dict(pending,transaction_id="posted",pending=False,pending_transaction_id="pending",amount=16)
        page=dict(added=[pending],modified=[],removed=[],next_cursor="first",has_more=False)
        with patch.object(service,"call",return_value=page):service.sync()
        page=dict(added=[posted],modified=[],removed=[],next_cursor="second",has_more=False)
        with patch.object(service,"call",return_value=page):
            service.sync()
            service.sync()
        self.assertEqual(PlaidSandboxTransaction.objects.count(),2)
        self.assertTrue(PlaidSandboxTransaction.objects.get(external_id="pending").removed)
        self.assertEqual(PlaidSandboxTransaction.objects.get(external_id="posted").amount,Decimal("-16"))
        self.assertFalse(ImportRow.objects.exists())
        self.assertFalse(JournalEntry.objects.exists())

    def test_checking_cannot_map_to_savings(self):
        a=self.connect().accounts.get()
        savings=Account.objects.create(number="1003",name="Savings",account_type="asset")
        with self.assertRaises(api.PlaidError):service.map_account(a.pk,savings.pk)

    def test_bad_change_rolls_back_all_pages(self):
        item=self.connect()
        good=dict(account_id="a",transaction_id="t",date="2026-11-25",name="Shop",amount=15,iso_currency_code="USD",pending=False)
        bad=dict(good,transaction_id="bad",amount="NaN")
        page=dict(added=[good,bad],modified=[],removed=[],next_cursor="first",has_more=False)
        with patch.object(service,"call",return_value=page):
            with self.assertRaises(api.PlaidError):service.sync()
        item.refresh_from_db()
        self.assertEqual(item.cursor,"")
        self.assertFalse(PlaidSandboxTransaction.objects.exists())

    def test_transport_rejects_live_tokens_before_network(self):
        with patch.object(api,"build_opener") as opener:
            with self.assertRaises(api.PlaidError):api.call("/accounts/get",access_token="access-production-example")
            with self.assertRaises(api.PlaidError):api.call("/item/public_token/exchange",public_token="public-production-example")
            opener.assert_not_called()

    def test_link_exchange_requires_session_and_csrf(self):
        from django.test import Client
        url=reverse("accounting:plaid_exchange")
        self.assertEqual(self.client.post(url,{"public_token":"public-sandbox-example"},content_type="application/json").status_code,400)
        strict=Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(strict.post(reverse("accounting:plaid_link_token"),{},content_type="application/json").status_code,403)
        with patch.object(api,"create_link",return_value="link-sandbox-example"):
            self.assertEqual(self.client.post(reverse("accounting:plaid_link_token")).status_code,200)
        session=self.client.session
        session["plaid_sandbox_link_started"]={"user":self.user.pk,"expires":0}
        session.save()
        with patch.object(service,"connect") as connect:
            self.assertEqual(self.client.post(url,{"public_token":"public-sandbox-example"},content_type="application/json").status_code,400)
            connect.assert_not_called()

    def test_update_link_reuses_item_and_cursor(self):
        item=self.connect()
        item.cursor="saved"
        item.save(update_fields=["cursor"])
        with patch.object(api,"call",return_value={"link_token":"link-sandbox-update"}) as call:
            response=self.client.post(reverse("accounting:plaid_update_link"))
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()["link_token"],"link-sandbox-update")
            self.assertEqual(call.call_args.kwargs["access_token"],"access-sandbox-example")
            self.assertNotIn("products",call.call_args.kwargs)
        item.refresh_from_db()
        self.assertEqual(item.cursor,"saved")
        self.assertEqual(PlaidSandboxItem.objects.count(),1)
        self.assertEqual(self.client.get(reverse("accounting:plaid_update_link")).status_code,405)
