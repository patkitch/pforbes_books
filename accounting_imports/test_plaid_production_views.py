from unittest.mock import patch
from django.test import TestCase,override_settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from . import plaid_production_views as views
from .models import PlaidProductionItem

class ProductionViewTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="live-view",is_staff=True)
        self.client.force_login(self.user)
    def test_local_disabled_even_with_credentials(self):
        with patch.object(views.api,"configured",return_value=True),patch.object(views.api,"create_link") as link:
            self.assertContains(self.client.get(reverse("accounting:plaid_production")),"Production disabled")
            self.assertEqual(self.client.post(reverse("accounting:plaid_production_link"),{"mode":"new","confirm":"yes"}).status_code,400)
            link.assert_not_called()
        self.assertFalse(PlaidProductionItem.objects.exists())
    def test_staff_required_and_post_only(self):
        self.assertEqual(self.client.get(reverse("accounting:plaid_production_link")).status_code,405)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("accounting:plaid_production")).status_code,302)
    def test_oauth_session_required(self):
        with patch.object(views,"ready",return_value=True):
            self.assertEqual(self.client.get(reverse("accounting:plaid_production_oauth"),{"oauth_state_id":"test"}).status_code,400)
            self.assertEqual(self.client.post(reverse("accounting:plaid_production_finish"),{},content_type="application/json").status_code,400)
    def test_new_link_and_callback_resume(self):
        with patch.object(views,"ready",return_value=True),patch.object(views.api,"create_link",return_value="link-production-test"):
            response=self.client.post(reverse("accounting:plaid_production_link"),{"mode":"new","confirm":"yes"})
            self.assertEqual(response.status_code,200)
            response=self.client.get(reverse("accounting:plaid_production_oauth"),{"oauth_state_id":"test"})
            self.assertContains(response,"receivedRedirectUri")
            self.assertContains(response,"link-production-test")
            with patch.object(views.service,"connect") as connect:
                self.assertEqual(self.client.post(reverse("accounting:plaid_production_finish"),{"public_token":"public-production-test"},content_type="application/json").status_code,200)
                connect.assert_called_once()
            self.assertNotIn("plaid_production_link",self.client.session)
