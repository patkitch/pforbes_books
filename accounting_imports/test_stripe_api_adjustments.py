"""Isolated verification tests: no network calls or real refunds."""
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase
from django.core.exceptions import ValidationError
from .stripe_api_adjustments import verify_adjustment


class APIAdjustmentEvidenceTests(SimpleTestCase):
    def setUp(self):
        self.a=SimpleNamespace(kind="refund",balance_id="txn_refund",refund_id="re_test",
            payout_id="po_test",day=date(2026,12,2),payment=SimpleNamespace(charge_id="ch_test"),
            amount=Decimal("-25"),fee=Decimal("0"),net=Decimal("-25"))
        self.item=dict(id="txn_refund",category="adjustment",kind="refund",source="re_test",
            gross=Decimal("-25"),fee=Decimal("0"),net=Decimal("-25"))
        self.balance=dict(id="txn_refund",currency="usd",source="re_test",amount=-2500,fee=0,net=-2500,
            created=int(datetime(2026,12,2,12,tzinfo=timezone.utc).timestamp()))
        self.refund=dict(id="re_test",livemode=True,status="succeeded",currency="usd",charge="ch_test",
            balance_transaction="txn_refund",amount=2500)

    def verify(self):
        with patch("accounting_imports.stripe_api_adjustments.preview_payout",return_value={"items":[self.item]}), patch(
            "accounting_imports.stripe_api_adjustments.get",side_effect=[self.balance,self.refund]):
            return verify_adjustment(self.a)

    def test_verified_refund(self):
        self.assertEqual(self.verify(),self.item)

    def test_pending_refund_rejected(self):
        self.refund["status"]="pending"
        with self.assertRaises(ValidationError):self.verify()

    def test_wrong_original_charge_rejected(self):
        self.refund["charge"]="ch_other"
        with self.assertRaises(ValidationError):self.verify()

    def test_wrong_amount_rejected(self):
        self.refund["amount"]=2400
        with self.assertRaises(ValidationError):self.verify()

    def test_wrong_payout_component_rejected(self):
        self.item["id"]="txn_other"
        with self.assertRaises(ValidationError):self.verify()

    def test_wrong_date_rejected(self):
        self.a.day=date(2026,12,1)
        with self.assertRaises(ValidationError):self.verify()

    def test_fee_credit_verified(self):
        self.a.kind="fee"
        self.a.amount=Decimal("0")
        self.a.fee=Decimal("-2")
        self.a.net=Decimal("2")
        self.item.update(kind="stripe_fee",source="fee_credit",gross=Decimal("0"),fee=Decimal("-2"),net=Decimal("2"))
        self.balance.update(source="fee_credit",amount=0,fee=-200,net=200)
        self.assertEqual(self.verify(),self.item)

    def test_unrecognized_fee_type_rejected(self):
        self.a.kind="fee"
        self.a.amount=Decimal("0")
        self.a.fee=Decimal("-2")
        self.a.net=Decimal("2")
        self.item.update(kind="adjustment",source="unknown",gross=Decimal("0"),fee=Decimal("-2"),net=Decimal("2"))
        self.balance.update(source="unknown",amount=0,fee=-200,net=200)
        with self.assertRaises(ValidationError):self.verify()
