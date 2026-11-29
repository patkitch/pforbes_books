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
