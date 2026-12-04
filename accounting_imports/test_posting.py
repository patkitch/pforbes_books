from datetime import date,datetime,timezone
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from accounting.models import Account,JournalEntry
from accounting_contacts.models import Vendor,Customer,Receipt,TransactionParty
from .models import ImportRow,ImportBatch,WooOrderImport,WooPayoutMatch
from .posting import build,post_selected

class PostingTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="poster",is_staff=True)
        self.client.force_login(self.user)
        self.bank=Account.objects.create(number="1002",name="Checking",account_type="asset")
        self.clear=Account.objects.create(number="1099",name="Stripe clearing",account_type="asset")
        self.rev=Account.objects.create(number="4014",name="Website Sales",account_type="income")
        self.fee=Account.objects.create(number="6001",name="Processing fee",account_type="expense")
        self.tax=Account.objects.create(number="2007",name="Sales tax payable",account_type="liability")
        self.vendor=Vendor.objects.create(name="Printer")
        self.batch=ImportBatch.objects.create(account_id=self.bank.pk,filename="bank.csv")
        self.cfg={"stripe_clearing":self.clear.pk,"website_revenue":self.rev.pk,"processor_fee":self.fee.pk,"tax_payable":self.tax.pk}
        self.day=date(2026,10,4)
    def row(self,amount,desc="Expense",review=None):
        return ImportRow.objects.create(batch=self.batch,account_id=self.bank.pk,transaction_date=self.day,description=desc,amount=amount,fingerprint=str(ImportRow.objects.count()).zfill(64),status="reviewed" if review else "pending",review_data=review or {})
    def expense(self):
        return self.row(-25,review={"classification":"expense","vendor":self.vendor.pk,"category":self.fee.pk})
    def test_expense_contact_and_duplicate(self):
        r=self.expense()
        e=post_selected(["bank:"+str(r.pk)],self.cfg,self.user)[0]
        self.assertEqual(e.status,"posted")
        self.assertEqual(JournalEntry.objects.get(pk=e.pk).status,"posted")
        self.assertIsNotNone(e.posted_at)
        self.assertEqual(e.lines.get(account=self.fee).debit,25)
        self.assertEqual(TransactionParty.objects.get(journal_entry_id=e.pk).vendor,self.vendor)
        r.refresh_from_db()
        self.assertEqual(r.status,"posted")
        with self.assertRaises(ValidationError): post_selected(["bank:"+str(r.pk)],self.cfg,self.user)
        self.assertEqual(self.client.post(reverse("accounting:import_status",args=[r.pk]),{"status":"excluded"}).status_code,400)
    def test_preview_approval(self):
        r=self.expense()
        url=reverse("accounting:posting_center")
        response=self.client.post(url,{"action":"preview","selected":"bank:"+str(r.pk),**self.cfg})
        self.assertTrue(response.context["token"])
        self.assertFalse(JournalEntry.objects.exists())
        r.refresh_from_db()
        self.assertEqual(r.status,"reviewed")
        response=self.client.post(url,{"action":"post","token":response.context["token"],"confirm":"yes"})
        self.assertEqual(len(response.context["result"]),1)
    def test_rollback(self):
        r=self.expense()
        bad=self.row(-1,review={"classification":"deferred"})
        with self.assertRaises(ValidationError): post_selected(["bank:"+str(r.pk),"bank:"+str(bad.pk)],self.cfg,self.user)
        self.assertFalse(JournalEntry.objects.exists())
    def test_sale_and_payout(self):
        c=Customer.objects.create(name="Buyer")
        receipt=Receipt.objects.create(customer=c,title="Sale",source="woocommerce",source_reference="order:88",receipt_type="sale",date=self.day,amount=106)
        o=WooOrderImport.objects.create(source_order_id=88,order_date=self.day,woo_status="completed",total=106,tax_total=6,payment_method="Stripe",review_status="receipted",receipt_id=receipt.pk,payload={"currency":"USD","date_paid":"2026-10-04T12:00:00","payment_method":"stripe"})
        o.tax_review={"account":self.tax.pk,"jurisdiction":"Kansas","evidence":"Verified order","amount":"6.00","reviewed_by":self.user.pk}
        o.save(update_fields=["tax_review"])
        r=self.row(103,"Stripe")
        WooPayoutMatch.objects.create(order=o,bank_row=r,processor="Stripe",gross=106,fee=3,net=103,evidence="Verified")
        entries=post_selected(["payout:"+str(r.pk),"woo:"+str(o.pk)],self.cfg,self.user)
        self.assertEqual(len(entries),2)
        self.assertEqual(entries[0].lines.get(account=self.rev).credit,100)
        self.assertEqual(entries[0].lines.get(account=self.tax).credit,6)
        self.assertEqual(entries[0].lines.get(account=self.clear).debit,103)
        self.assertEqual(entries[1].lines.get(account=self.clear).credit,103)
        receipt.refresh_from_db()
        self.assertEqual(receipt.journal_entry_id,entries[0].pk)
    def test_vendor_credit(self):
        r=self.row(7,review={"classification":"vendor_credit","vendor":self.vendor.pk,"category":self.fee.pk})
        e=post_selected(["bank:"+str(r.pk)],self.cfg,self.user)[0]
        self.assertEqual(e.lines.get(account=self.fee).credit,7)

    def test_inline_expense_posts_once(self):
        r=self.row(-25)
        url=reverse("accounting:quick_expense",args=[r.pk])
        data={"action":"post","vendor":self.vendor.pk,"category":self.fee.pk,"memo":"Print supplies"}
        self.assertEqual(self.client.post(url,data).status_code,302)
        r.refresh_from_db()
        self.assertEqual(r.status,"posted")
        self.assertEqual(JournalEntry.objects.count(),1)
        self.client.post(url,data)
        self.assertEqual(JournalEntry.objects.count(),1)

    def test_existing_match_no_duplicate_journal(self):
        from accounting.models import JournalLine
        from accounting.services import post_entry
        e=JournalEntry.objects.create(date=self.day,description="Existing deposit",source="manual")
        JournalLine.objects.create(entry=e,account=self.bank,debit=64)
        JournalLine.objects.create(entry=e,account=self.rev,credit=64)
        post_entry(e.pk,actor=self.user)
        r=self.row(64,"Existing deposit")
        url=reverse("accounting:match_existing",args=[r.pk])
        self.assertContains(self.client.get(url),"Existing deposit")
        self.assertEqual(self.client.post(url,{"entry":e.pk,"confirm":"yes"}).status_code,302)
        r.refresh_from_db()
        self.assertEqual(r.status,"posted")
        self.assertEqual(r.review_data["matched_journal"],e.pk)
        self.assertEqual(JournalEntry.objects.count(),1)
        other=self.row(64,"Another deposit")
        self.client.post(reverse("accounting:match_existing",args=[other.pk]),{"entry":e.pk,"confirm":"yes"})
        other.refresh_from_db()
        self.assertEqual(other.status,"pending")

    def test_category_correction_preserves_bank_and_original(self):
        from accounting.models import JournalLine, AuditEvent
        from accounting.services import post_entry
        wrong=Account.objects.create(number="4012",name="Print sales",account_type="income")
        e=JournalEntry.objects.create(date=self.day,description="Website deposit",source="manual")
        JournalLine.objects.create(entry=e,account=self.bank,debit=64)
        line=JournalLine.objects.create(entry=e,account=wrong,credit=64)
        post_entry(e.pk,actor=self.user)
        url=reverse("accounting:transaction_correct",args=[e.pk])
        preview=self.client.post(url,{"action":"preview","line":line.pk,"category":self.rev.pk,"reason":"Website sale"})
        self.assertTrue(preview.context["token"])
        self.assertEqual(JournalEntry.objects.count(),1)
        data={"action":"post","token":preview.context["token"],"confirm":"yes"}
        self.assertEqual(self.client.post(url,data).status_code,302)
        correction=JournalEntry.objects.get(source="category_correction")
        self.assertEqual(correction.lines.get(account=wrong).debit,64)
        self.assertEqual(correction.lines.get(account=self.rev).credit,64)
        self.assertFalse(correction.lines.filter(account=self.bank).exists())
        self.assertEqual(e.lines.get(account=wrong).credit,64)
        self.assertTrue(AuditEvent.objects.filter(entry=e,action="category_corrected").exists())
        self.client.post(url,data)
        self.assertEqual(JournalEntry.objects.count(),2)

    def test_adjusted_group_posts_exact_net(self):
        from accounting_contacts.models import Receipt
        from .models import StripePaymentImport,StripeGroupMatch,StripeGroupMember,StripeGroupAdjustment,StripeAdjustment
        c=Customer.objects.create(name="Buyer")
        r=Receipt.objects.create(customer=c,title="Sale",source="woocommerce",source_reference="order:89",receipt_type="sale",date=self.day,amount=100)
        o=WooOrderImport.objects.create(source_order_id=89,order_date=self.day,woo_status="completed",total=100,payment_method="Stripe",review_status="receipted",receipt_id=r.pk,payload={"currency":"USD","date_paid":"2026-10-04T12:00:00","payment_method":"stripe"})
        p=StripePaymentImport.objects.create(charge_id="ch_adjusted",created_utc=datetime(2026,10,4,12,tzinfo=timezone.utc),gross=100,fee=3,refunded=0,currency="usd",payment_status="Paid",captured=True,payout_id="po_adjusted",woo_order_number=89,imported_by=self.user)
        bank=self.row(95,"Stripe payout")
        group=StripeGroupMatch.objects.create(payout_id="po_adjusted",bank_row=bank,gross=100,fee=5,net=95,evidence="Verified",created_by=self.user)
        StripeGroupMember.objects.create(group=group,payment=p,order=o,gross=100,fee=3,net=97)
        a=StripeAdjustment.objects.create(balance_id="txn_fee",payout_id="po_adjusted",day=self.day,kind="fee",amount=0,fee=2,net=-2,evidence="Verified",created_by=self.user)
        StripeGroupAdjustment.objects.create(group=group,adjustment=a,amount=0,fee=2,net=-2)
        entries=post_selected(["woo:"+str(o.pk),"adjustment:"+str(a.pk),"payout:"+str(bank.pk)],self.cfg,self.user)
        self.assertEqual(len(entries),3)
        self.assertEqual(entries[-1].lines.get(account=self.bank).debit,95)
        self.assertEqual(sum((l.debit-l.credit for e in entries for l in e.lines.filter(account=self.clear)),Decimal("0")),0)

    def test_pending_woo_preview_creates_receipt_only_on_approval(self):
        o=WooOrderImport.objects.create(source_order_id=90,order_date=self.day,woo_status="completed",total=100,payment_method="Stripe",payload={
            "id":90,"date_created":"2026-10-04T12:00:00","date_paid":"2026-10-04T12:00:00","currency":"USD","total":"100.00","payment_method":"stripe",
            "billing":{"first_name":"New","last_name":"Buyer","email":"new@example.com"},
            "line_items":[{"name":"Original artwork","quantity":1,"total":"100.00"}],
            "meta_data":[{"key":"_stripe_fee","value":"3.00"}]})
        url=reverse("accounting:posting_center")
        response=self.client.post(url,{"action":"preview","selected":"woo:"+str(o.pk),**self.cfg})
        self.assertTrue(response.context["token"],response.context.get("error"))
        self.assertFalse(Receipt.objects.exists())
        self.assertFalse(Customer.objects.exists())
        self.assertFalse(JournalEntry.objects.exists())
        response=self.client.post(url,{"action":"post","token":response.context["token"],"confirm":"yes"})
        self.assertEqual(len(response.context["result"]),1,response.context.get("error"))
        self.assertEqual(Receipt.objects.count(),1)
        self.assertEqual(Customer.objects.count(),1)
        self.assertEqual(JournalEntry.objects.count(),1)
        o.refresh_from_db()
        self.assertEqual(o.review_status,"receipted")
        self.assertEqual(Receipt.objects.get().journal_entry_id,JournalEntry.objects.get().pk)

    def test_existing_woo_settlement_with_category_correction(self):
        from accounting.models import JournalLine
        from accounting.services import post_entry
        from accounting_profile.models import AccountingSettings
        from accounting.reclassify import create_correction
        from .models import ExistingWooSettlement
        from .posting import existing
        AccountingSettings.objects.create(pk=1,posting_mapping=self.cfg)
        wrong=Account.objects.create(number="4012",name="Print Sales",account_type="income")
        customer=Customer.objects.create(name="Buyer")
        receipt=Receipt.objects.create(customer=customer,title="Sale",source="woocommerce",source_reference="order:7366",receipt_type="sale",date=self.day,amount=Decimal("66.22"))
        o=WooOrderImport.objects.create(source_order_id=7366,order_date=self.day,woo_status="completed",total=Decimal("66.22"),tax_total=Decimal("6.22"),payment_method="Stripe",review_status="receipted",receipt_id=receipt.pk,payload={"currency":"USD","date_paid":"2026-10-04T12:00:00","payment_method":"stripe"})
        o.tax_review={"account":self.tax.pk,"jurisdiction":"Kansas","evidence":"Verified order","amount":"6.22","reviewed_by":self.user.pk}
        o.save(update_fields=["tax_review"])
        row=self.row(64,"Stripe")
        match=WooPayoutMatch.objects.create(order=o,bank_row=row,processor="Stripe",gross=Decimal("66.22"),fee=Decimal("2.22"),net=64,evidence="Verified")
        e=JournalEntry.objects.create(date=self.day,description="Postcards",source="manual")
        JournalLine.objects.create(entry=e,account=self.bank,debit=64)
        JournalLine.objects.create(entry=e,account=self.fee,debit=Decimal("2.22"))
        line=JournalLine.objects.create(entry=e,account=wrong,credit=60)
        JournalLine.objects.create(entry=e,account=self.tax,credit=Decimal("6.22"))
        post_entry(e.pk,actor=self.user)
        e.refresh_from_db()
        line.refresh_from_db()
        create_correction(e,line,self.rev,"Website sale",self.user)
        url=reverse("accounting:woo_payout",args=[o.pk])
        self.assertContains(self.client.get(url),"Postcards")
        with self.assertRaises(ValidationError): post_selected(["woo:"+str(o.pk)],self.cfg,self.user)
        self.assertEqual(self.client.post(url,{"action":"existing","entry":e.pk,"confirm":"yes"}).status_code,302)
        self.assertEqual(JournalEntry.objects.count(),2)
        row.refresh_from_db();receipt.refresh_from_db()
        self.assertEqual(row.status,"posted")
        self.assertEqual(receipt.journal_entry_id,e.pk)
        self.assertEqual(existing("woo:"+str(o.pk)).pk,e.pk)
        self.assertEqual(ExistingWooSettlement.objects.count(),1)
        self.assertEqual(self.client.post(url,{"action":"undo","confirm":"yes"}).status_code,400)

    def test_taxable_woo_requires_verification(self):
        from .tax_review import verified_account
        o=WooOrderImport.objects.create(source_order_id=91,order_date=self.day,woo_status="completed",total=Decimal("106.00"),tax_total=Decimal("6.00"),payload={})
        with self.assertRaises(ValidationError): verified_account(o)
        url=reverse("accounting:woo_tax_review",args=[o.pk])
        data={"account":self.tax.pk,"jurisdiction":"California","evidence":"Order tax line","confirm":"on"}
        self.assertEqual(self.client.post(url,data).status_code,200)
        o.refresh_from_db()
        self.assertFalse(o.tax_review)
        self.assertEqual(self.client.post(url,{**data,"jurisdiction":"Kansas"}).status_code,302)
        o.refresh_from_db()
        self.assertEqual(verified_account(o),self.tax)

    def test_jurisdiction_disambiguation(self):
        from .tax_review import jurisdiction_matches
        mo=Account.objects.create(number="2010",name="Missouri payable",account_type="liability")
        self.assertFalse(jurisdiction_matches(self.tax,"Kansas City, Missouri"))
        self.assertTrue(jurisdiction_matches(mo,"Kansas City, Missouri"))
        self.assertTrue(jurisdiction_matches(self.tax,"Overland Park, Kansas"))
        self.assertFalse(jurisdiction_matches(mo,"California"))
