import os
from unittest.mock import patch
from django.test import TestCase
from cryptography.fernet import Fernet
from . import plaid_production_client as api
from .plaid_client import PlaidError
from .models import PlaidProductionItem,PlaidSandboxItem
from django.contrib.auth import get_user_model

class ProductionIsolationTests(TestCase):
    def setUp(self):
        env=dict(PLAID_PRODUCTION_ENABLED="yes",PLAID_CLIENT_ID="client",PLAID_PRODUCTION_SECRET="production-test",PLAID_SANDBOX_SECRET="sandbox-test",PLAID_PRODUCTION_ENCRYPTION_KEY=Fernet.generate_key().decode(),PLAID_TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),PLAID_PRODUCTION_REDIRECT_URI="https://example.com/accounting/plaid/oauth/")
        p=patch.dict(os.environ,env)
        p.start()
        self.addCleanup(p.stop)
    def test_disabled_before_network(self):
        with patch.dict(os.environ,{"PLAID_PRODUCTION_ENABLED":"no"}),patch.object(api,"build_opener") as opener:
            with self.assertRaises(PlaidError):api.call("/accounts/get",access_token="access-production-example")
            opener.assert_not_called()
    def test_requires_https_and_separate_secrets(self):
        for key,value in [("PLAID_PRODUCTION_REDIRECT_URI","http://localhost:8003/oauth/"),("PLAID_PRODUCTION_SECRET","sandbox-test"),("PLAID_PRODUCTION_ENCRYPTION_KEY",os.environ["PLAID_TOKEN_ENCRYPTION_KEY"])]:
            with patch.dict(os.environ,{key:value}):self.assertFalse(api.configured())
    def test_environment_tokens_cannot_cross(self):
        with patch.object(api,"build_opener") as opener:
            with self.assertRaises(PlaidError):api.call("/accounts/get",access_token="access-sandbox-example")
            with self.assertRaises(PlaidError):api.call("/sandbox/public_token/create")
            opener.assert_not_called()
        token=api.encrypt("access-production-example")
        self.assertEqual(api.decrypt(token),"access-production-example")
        self.assertNotIn("access-production-example",token)
    def test_update_link_has_no_new_products(self):
        with patch.object(api,"call",return_value={"link_token":"link-production-test"}) as call:
            api.create_link(1,"access-production-example")
            self.assertNotIn("products",call.call_args.kwargs)
            self.assertEqual(call.call_args.kwargs["access_token"],"access-production-example")
            self.assertTrue(call.call_args.kwargs["redirect_uri"].startswith("https://"))
    def test_separate_connection_records(self):
        user=get_user_model().objects.create_user(username="production-test")
        PlaidSandboxItem.objects.create(item_id="sandbox",encrypted_token="sandbox",created_by=user)
        PlaidProductionItem.objects.create(item_id="production",encrypted_token=api.encrypt("access-production-example"),created_by=user)
        self.assertEqual(PlaidSandboxItem.objects.count(),1)
        self.assertEqual(PlaidProductionItem.objects.count(),1)


class ProductionRetrievalTests(ProductionIsolationTests):
    # Inherit isolation checks so the same configuration guards are exercised
    # alongside source retrieval.
    def setUp(self):
        super().setUp()
        from accounting.models import Account
        self.actor=get_user_model().objects.create_user(username="retrieval",is_staff=True)
        self.ledger=Account.objects.create(number="1002",name="Checking (1234)",account_type="asset")
    def connect_and_refresh(self):
        from . import plaid_production_service as service
        with patch.object(api,"call",return_value={"item_id":"real-test","access_token":"access-production-test"}):
            item=service.connect("public-production-test",self.actor)
        data={"item":{"item_id":"real-test","institution_id":"ins-test"},"accounts":[{"account_id":"a","name":"Checking","mask":"1234","type":"depository","subtype":"checking","balances":{"iso_currency_code":"USD"}}]}
        with patch.object(api,"call",return_value=data):
            service.refresh_accounts()
        return item
    def test_refresh_failure_preserves_item(self):
        from . import plaid_production_service as service
        with patch.object(api,"call",return_value={"item_id":"real-test","access_token":"access-production-test"}):
            item=service.connect("public-production-test",self.actor)
        with patch.object(api,"call",side_effect=PlaidError("NETWORK")):
            with self.assertRaises(PlaidError):service.refresh_accounts()
        self.assertEqual(PlaidProductionItem.objects.count(),1)
        with self.assertRaises(PlaidError):service.connect("public-production-other",self.actor)
    def test_map_requires_mask_and_start(self):
        from . import plaid_production_service as service
        from datetime import date
        a=self.connect_and_refresh().accounts.get()
        with self.assertRaises(PlaidError):service.map_account(a.pk,self.ledger.pk,date(2026,11,1),"9999")
        service.map_account(a.pk,self.ledger.pk,date(2026,11,1),"1234")
        a.refresh_from_db()
        self.assertEqual(a.ledger_account_id,self.ledger.pk)
        self.assertEqual(a.start_date,date(2026,11,1))
    def test_sync_isolated_and_idempotent(self):
        from . import plaid_production_service as service
        from .models import PlaidProductionTransaction,ImportRow
        from accounting.models import JournalEntry
        item=self.connect_and_refresh()
        row=dict(account_id="a",transaction_id="t",date="2026-11-25",name="Shop",amount=15.25,iso_currency_code="USD",pending=False)
        page=dict(added=[row],modified=[],removed=[],next_cursor="next",has_more=False)
        with patch.object(api,"call",return_value=page):
            service.sync()
            service.sync()
        self.assertEqual(PlaidProductionTransaction.objects.count(),1)
        self.assertFalse(ImportRow.objects.exists())
        self.assertFalse(JournalEntry.objects.exists())
        item.refresh_from_db()
        self.assertEqual(item.cursor,"next")
    def test_sync_failure_does_not_advance(self):
        from . import plaid_production_service as service
        from .models import PlaidProductionTransaction
        item=self.connect_and_refresh()
        good=dict(account_id="a",transaction_id="t",date="2026-11-25",name="Shop",amount=15.25,iso_currency_code="USD",pending=False)
        bad=dict(good,transaction_id="bad",amount="NaN")
        with patch.object(api,"call",return_value=dict(added=[good,bad],modified=[],removed=[],next_cursor="next",has_more=False)):
            with self.assertRaises(PlaidError):service.sync()
        item.refresh_from_db()
        self.assertEqual(item.cursor,"")
        self.assertFalse(PlaidProductionTransaction.objects.exists())
