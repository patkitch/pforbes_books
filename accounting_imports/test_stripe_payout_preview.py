from decimal import Decimal
from unittest.mock import patch
from django.test import SimpleTestCase
from .stripe_api_client import StripeReadError
from .stripe_payout_preview import preview_payout


class StripePayoutPreviewTests(SimpleTestCase):
    def setUp(self):
        self.payout=dict(id="po_example",livemode=True,currency="usd",automatic=True,status="paid",
                         reconciliation_status="completed",amount=1575,balance_transaction="txn_payout")
        self.charge=dict(id="txn_charge",source="ch_example",type="charge",currency="usd",amount=1653,fee=78,net=1575)

    def preview(self,rows):
        with patch("accounting_imports.stripe_payout_preview.get",return_value=self.payout), patch(
            "accounting_imports.stripe_payout_preview.list_all",return_value=rows) as members:
            result=preview_payout("po_example")
            members.assert_called_once_with("/v1/balance_transactions",payout="po_example")
            return result

    def test_single_charge(self):
        result=self.preview([self.charge])
        self.assertEqual(result["amount"],Decimal("15.75"))
        self.assertTrue(result["charge_only"])

    def test_group(self):
        self.payout["amount"]=2575
        second=dict(self.charge,id="txn_second",source="ch_second",amount=1050,fee=50,net=1000)
        result=self.preview([self.charge,second])
        self.assertEqual(len(result["items"]),2)
        self.assertEqual(result["fee"],Decimal("1.28"))

    def test_payout_transfer_excluded(self):
        transfer=dict(id="txn_payout",source="po_example",type="payout",currency="usd",amount=-1575,fee=0,net=-1575)
        self.assertEqual(len(self.preview([self.charge,transfer])["items"]),1)

    def test_incomplete_group_rejected(self):
        self.payout["amount"]=2000
        with self.assertRaises(StripeReadError):
            self.preview([self.charge])

    def test_adjustment_visible_not_charge_only(self):
        self.payout["amount"]=1475
        refund=dict(id="txn_refund",source="re_example",type="refund",currency="usd",amount=-100,fee=0,net=-100)
        self.assertFalse(self.preview([self.charge,refund])["charge_only"])

    def test_duplicate_rejected(self):
        with self.assertRaises(StripeReadError):
            self.preview([self.charge,self.charge])

    def test_pending_reconciliation_rejected(self):
        self.payout["reconciliation_status"]="in_progress"
        with self.assertRaises(StripeReadError):
            self.preview([self.charge])

    def reserve(self,kind,amount,id):
        return dict(id=id,source="",type="payout_minimum_balance_"+kind,currency="usd",amount=amount,fee=0,net=amount)

    def test_offsetting_minimum_balance(self):
        result=self.preview([self.charge,self.reserve("hold",-1000,"txn_hold"),self.reserve("release",1000,"txn_release")])
        self.assertEqual(result["sales_gross"],Decimal("16.53"))
        self.assertEqual(result["sales_fees"],Decimal(".78"))
        self.assertEqual(result["held_change"],0)
        self.assertEqual(result["holds"],10)
        self.assertEqual(result["releases"],10)
        self.assertFalse(result["has_other"])

    def test_increase_held_funds(self):
        self.payout["amount"]=575
        result=self.preview([self.charge,self.reserve("hold",-1000,"txn_hold")])
        self.assertEqual(result["held_change"],10)
        self.assertEqual(result["amount"],Decimal("5.75"))

    def test_decrease_held_funds(self):
        self.payout["amount"]=2575
        result=self.preview([self.charge,self.reserve("release",1000,"txn_release")])
        self.assertEqual(result["held_change"],-10)

    def test_invalid_hold_sign(self):
        with self.assertRaises(StripeReadError):
            self.preview([self.charge,self.reserve("hold",1000,"txn_hold")])

    def test_reserve_fee_rejected(self):
        row=self.reserve("release",1000,"txn_release")
        row.update(fee=100,net=900)
        with self.assertRaises(StripeReadError):
            self.preview([self.charge,row])
