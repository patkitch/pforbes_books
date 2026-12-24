from datetime import date
from decimal import Decimal
from django.test import TestCase,override_settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from accounting_profile.models import TaxJurisdictionRate,TaxSaleAllocation
from .models import Account,JournalEntry,JournalLine
from .tax_allocations import quarter_review,component_suggestion

class TaxAllocationTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="tax_alloc",is_staff=True)
        self.client.force_login(self.user)
        sale=Account.objects.create(number="4014",name="Web sales",account_type="income")
        tax=Account.objects.create(number="2007",name="KS tax",account_type="liability")
        bank=Account.objects.create(number="1002",name="Checking",account_type="asset")
        self.e=JournalEntry.objects.create(date=date(2026,10,1),status="posted")
        JournalLine.objects.create(entry=self.e,account=sale,credit=100)
        JournalLine.objects.create(entry=self.e,account=tax,credit=9)
        JournalLine.objects.create(entry=self.e,account=bank,debit=109)
        self.rate=TaxJurisdictionRate.objects.create(state="KS",county="Example",city="Example",code="TEST",effective_from=date(2026,1,1),state_rate=6,county_rate=1,city_rate=2,district_rate=0,evidence="Test only",verified_by=self.user)
        self.url=reverse("accounting:tax_allocate",args=[self.e.pk])
        self.data=dict(treatment="jurisdiction",rate=self.rate.pk,taxable="100",state_tax="6",county_tax="1",city_tax="2",district_tax="0",evidence="Test evidence",confirm="on")
    def test_revision_audits_without_new_journal(self):
        self.assertEqual(self.client.post(self.url,self.data).status_code,302)
        self.assertEqual(self.client.post(self.url,{**self.data,"revise":"1","evidence":"Updated"}).status_code,200)
        self.assertEqual(self.client.post(self.url,{**self.data,"revise":"1","evidence":"Updated","correction_reason":"Verified source"}).status_code,302)
        self.assertEqual(TaxSaleAllocation.objects.count(),1)
        self.assertEqual(JournalEntry.objects.count(),1)
        self.assertEqual(self.e.audit_events.get().action,"tax_allocation_revised")
        self.assertEqual(quarter_review(date(2026,10,1),date(2026,12,31))["groups"][0]["tax"],Decimal("9"))
    @override_settings(ACCOUNTING_LOCK_THROUGH_DATE="2026-12-31")
    def test_closed_allocation_blocked(self):
        self.assertEqual(self.client.post(self.url,self.data).status_code,200)
        self.assertFalse(TaxSaleAllocation.objects.exists())
    def test_prefill_exact_only(self):
        lines=[dict(label="State",tax_total="6"),dict(label="County",tax_total="1"),dict(label="City",tax_total="2")]
        self.assertEqual(component_suggestion(lines,Decimal("9"))["state_tax"],Decimal("6"))
        self.assertEqual(component_suggestion(lines,Decimal("8")),{})

    def test_non_taxable_rejects_posted_tax(self):
        response=self.client.post(self.url,dict(treatment="nontaxable",deduction_reason="Out of state",confirm="on"))
        self.assertEqual(response.status_code,200)
        self.assertFalse(TaxSaleAllocation.objects.exists())

    def test_non_taxable_needs_only_reason(self):
        from accounting_imports.models import WooOrderImport
        e=JournalEntry.objects.create(date=date(2026,11,23),status="posted",source="reviewed_import",source_reference="woo:999")
        JournalLine.objects.create(entry=e,account=Account.objects.get(number="4014"),credit=25)
        JournalLine.objects.create(entry=e,account=Account.objects.get(number="1002"),debit=25)
        WooOrderImport.objects.create(pk=999,source_order_id=7650,order_date=e.date,total=25,woo_status="completed",payload={"shipping":{"city":"El Cajon","state":"CA","country":"US"}})
        url=reverse("accounting:tax_allocate",args=[e.pk])
        self.assertContains(self.client.get(url),"El Cajon, CA, US")
        self.assertEqual(self.client.post(url,dict(treatment="nontaxable",deduction_reason="Shipped outside filing scope",confirm="on")).status_code,302)
        a=TaxSaleAllocation.objects.get(journal_id=e.pk)
        self.assertEqual(a.snapshot["treatment"],"nontaxable")
        self.assertEqual(Decimal(a.snapshot["taxable"]),0)
        self.assertEqual(JournalEntry.objects.count(),2)
        self.assertEqual(quarter_review(date(2026,10,1),date(2026,12,31))["excluded"][0]["treatment"],"Non-taxable")

    def test_non_taxable_switch_discards_hidden_fields_but_not_posted_tax(self):
        e=JournalEntry.objects.create(date=date(2026,11,23),status="posted")
        JournalLine.objects.create(entry=e,account=Account.objects.get(number="4014"),credit=25)
        JournalLine.objects.create(entry=e,account=Account.objects.get(number="1002"),debit=25)
        url=reverse("accounting:tax_allocate",args=[e.pk])
        response=self.client.get(url)
        self.assertContains(response,'form:has(input[name="treatment"][value="nontaxable"]:checked) #taxable-fields',html=False)
        self.assertEqual(self.client.post(url,{**self.data,"treatment":"nontaxable","deduction_reason":"Verified outside filing scope"}).status_code,302)
        saved=TaxSaleAllocation.objects.get(journal_id=e.pk)
        self.assertIsNone(saved.rate_id)
        self.assertEqual(Decimal(saved.snapshot["taxable"]),0)
        self.assertEqual(Decimal(saved.snapshot["state_tax"]),0)
        self.assertContains(self.client.get(url),"Non-taxable")
        self.assertNotContains(self.client.get(url),"State tax:")
        self.assertEqual(JournalEntry.objects.count(),2)
        self.assertEqual(self.client.post(self.url,{**self.data,"treatment":"nontaxable","deduction_reason":"Incorrect classification"}).status_code,200)
        self.assertFalse(TaxSaleAllocation.objects.filter(journal_id=self.e.pk).exists())
