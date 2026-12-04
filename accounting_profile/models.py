"""Business identity for the single-company accounting test.

This is not multi-company ledger isolation or a credential vault.
Never store complete SSNs/EINs here.
"""
from django.db import models


class BusinessProfile(models.Model):
    id = models.BigAutoField(primary_key=True)
    SOLE = "sole"
    LLC = "llc"
    CORPORATION = "corporation"
    PARTNERSHIP = "partnership"
    OTHER = "other"
    ENTITY_TYPES = [
        (SOLE, "Sole proprietorship"),
        (LLC, "Limited liability company (LLC)"),
        (CORPORATION, "Corporation"),
        (PARTNERSHIP, "Partnership"),
        (OTHER, "Other"),
    ]
    TAX_IDS = [
        ("none", "Not provided"),
        ("ssn", "SSN (last four only)"),
        ("ein", "EIN (last four only)"),
    ]

    # Single-business v1: do not create a second profile and assume that
    # all journals, bank accounts and customers become company-scoped.
    display_name = models.CharField(max_length=160)
    legal_name = models.CharField(max_length=160, blank=True)
    entity_type = models.CharField(max_length=20, choices=ENTITY_TYPES, default=SOLE)
    tax_id_type = models.CharField(max_length=4, choices=TAX_IDS, default="none")
    tax_id_last_four = models.CharField(max_length=4, blank=True)
    address_line_1 = models.CharField(max_length=180, blank=True)
    address_line_2 = models.CharField(max_length=180, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=40, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = models.CharField(max_length=80, default="United States")
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=30, blank=True)
    website = models.URLField(blank=True)
    industry = models.CharField(max_length=160, blank=True)
    legal_address_line_1 = models.CharField(max_length=180, blank=True)
    legal_address_line_2 = models.CharField(max_length=180, blank=True)
    legal_city = models.CharField(max_length=100, blank=True)
    legal_state = models.CharField(max_length=40, blank=True)
    legal_postal_code = models.CharField(max_length=20, blank=True)
    legal_country = models.CharField(max_length=80, blank=True)
    customer_email = models.EmailField(blank=True)
    customer_address_line_1 = models.CharField(max_length=180, blank=True)
    customer_address_line_2 = models.CharField(max_length=180, blank=True)
    customer_city = models.CharField(max_length=100, blank=True)
    customer_state = models.CharField(max_length=40, blank=True)
    customer_postal_code = models.CharField(max_length=20, blank=True)
    customer_country = models.CharField(max_length=80, blank=True)
    branding_logo_url = models.URLField(blank=True)
    notes = models.TextField(blank=True)

    def clean(self):
        from django.core.exceptions import ValidationError
        super().clean()
        if self.tax_id_last_four and (
            len(self.tax_id_last_four) != 4 or not self.tax_id_last_four.isascii()
            or not self.tax_id_last_four.isdigit()
        ):
            raise ValidationError({"tax_id_last_four": "Enter only the last four digits."})
        if self.tax_id_type == "none" and self.tax_id_last_four:
            raise ValidationError({"tax_id_last_four": "Choose SSN or EIN, or leave this blank."})

    def __str__(self):
        return self.display_name


class AccountingSettings(models.Model):
    """Single ledger settings; personal statement balances never enter this model."""
    working_year = models.PositiveSmallIntegerField(default=2027)
    accounting_method = models.CharField(max_length=10, default="cash", choices=[("cash","Cash basis"),("accrual","Accrual")])
    posting_mapping = models.JSONField(default=dict, blank=True)


class PeriodControl(models.Model):
    """Singleton cutoff; changes are recorded separately."""
    closed_through = models.DateField(null=True,blank=True)

class PeriodControlEvent(models.Model):
    previous = models.DateField(null=True,blank=True)
    current = models.DateField(null=True,blank=True)
    reason = models.TextField()
    actor = models.ForeignKey("auth.User",on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

class StatementReview(models.Model):
    """Immutable verification snapshot, not a financial journal."""
    account_id = models.PositiveBigIntegerField()
    start = models.DateField()
    end = models.DateField()
    snapshot = models.JSONField()
    evidence = models.TextField()
    actor = models.ForeignKey("auth.User",on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class TaxJurisdictionRate(models.Model):
    """Immutable, verified version of a jurisdiction's combined tax rate."""
    state = models.CharField(max_length=2,choices=[("KS","Kansas"),("MO","Missouri")])
    county = models.CharField(max_length=100)
    city = models.CharField(max_length=100,blank=True)
    code = models.CharField(max_length=40)
    special_district = models.CharField(max_length=160,blank=True)
    effective_from = models.DateField()
    state_rate = models.DecimalField(max_digits=7,decimal_places=4)
    county_rate = models.DecimalField(max_digits=7,decimal_places=4)
    city_rate = models.DecimalField(max_digits=7,decimal_places=4)
    district_rate = models.DecimalField(max_digits=7,decimal_places=4)
    evidence = models.TextField()
    verified_by = models.ForeignKey("auth.User",on_delete=models.PROTECT)
    verified_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=["state","code","effective_from"],name="unique_tax_rate_version")]
        ordering=["state","county","city","code","-effective_from"]
    @property
    def combined(self):
        return self.state_rate+self.county_rate+self.city_rate+self.district_rate
    def __str__(self):
        return f"{self.code} — {self.city or 'Unincorporated'}, {self.county}, {self.state} ({self.combined}% from {self.effective_from})"

class TaxSaleAllocation(models.Model):
    """Verified reporting classification; never creates another journal."""
    journal_id = models.PositiveBigIntegerField(unique=True)
    rate = models.ForeignKey(TaxJurisdictionRate,on_delete=models.PROTECT,null=True,blank=True)
    snapshot = models.JSONField()
    evidence = models.TextField()
    actor = models.ForeignKey("auth.User",on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
