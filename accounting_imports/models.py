"""Staging records only: never journal entries."""
from django.db import models


class ImportBatch(models.Model):
    id = models.BigAutoField(primary_key=True)
    account_id = models.PositiveBigIntegerField()
    filename = models.CharField(max_length=255)
    statement_summary = models.JSONField(default=dict, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="undone_import_batches")
    undone_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, blank=True
    )

    class Meta:
        ordering = ["-created_at", "-pk"]


class ImportRow(models.Model):
    id = models.BigAutoField(primary_key=True)
    PENDING = "pending"
    EXCLUDED = "excluded"
    REVIEWED = "reviewed"
    POSTED = "posted"
    STATUSES = [(PENDING, "Pending"), (EXCLUDED, "Excluded"), (REVIEWED, "Reviewed — not posted"), (POSTED, "Posted")]
    batch = models.ForeignKey(ImportBatch, on_delete=models.PROTECT, related_name="rows")
    account_id = models.PositiveBigIntegerField()
    transaction_date = models.DateField()
    description = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    source_details = models.JSONField(default=dict, blank=True)
    fingerprint = models.CharField(max_length=64)
    occurrence = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=12, choices=STATUSES, default=PENDING)
    note = models.CharField(max_length=255, blank=True)
    review_data = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["transaction_date", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["account_id", "fingerprint", "occurrence"],
                name="unique_import_row_per_account_occurrence",
            )
        ]


class WooOrderImport(models.Model):
    id = models.BigAutoField(primary_key=True)
    """Staged WooCommerce order snapshot; never a posted accounting transaction."""
    PENDING = "pending"
    EXCLUDED = "excluded"
    RECEIPTED = "receipted"
    REVIEW_STATES = [
        (PENDING, "Pending review"),
        (EXCLUDED, "Excluded"),
        (RECEIPTED, "Internal receipt created"),
    ]
    source_order_id = models.PositiveBigIntegerField(unique=True)
    order_date = models.DateField()
    woo_status = models.CharField(max_length=30)
    customer_name = models.CharField(max_length=200, blank=True)
    payment_method = models.CharField(max_length=120, blank=True)
    payment_reference = models.CharField(max_length=180, blank=True)
    total = models.DecimalField(max_digits=14, decimal_places=2)
    tax_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    shipping_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    payload = models.JSONField()
    review_status = models.CharField(max_length=12, choices=REVIEW_STATES, default=PENDING)
    receipt_id = models.PositiveBigIntegerField(null=True, blank=True)
    tax_review = models.JSONField(default=dict,blank=True)
    imported_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-order_date", "-pk"]


class CardPaymentMatch(models.Model):
    id = models.BigAutoField(primary_key=True)
    bank_row = models.ForeignKey(ImportRow, on_delete=models.PROTECT, related_name="bank_payment_matches")
    card_row = models.ForeignKey(ImportRow, on_delete=models.PROTECT, related_name="card_payment_matches")
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, related_name="created_payment_matches")
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="undone_payment_matches")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["bank_row"], condition=models.Q(undone_at__isnull=True), name="unique_active_bank_payment_match"),
            models.UniqueConstraint(fields=["card_row"], condition=models.Q(undone_at__isnull=True), name="unique_active_card_payment_match"),
        ]


class WooPayoutMatch(models.Model):
    id = models.BigAutoField(primary_key=True)
    order = models.ForeignKey(WooOrderImport, on_delete=models.PROTECT, related_name="payout_matches")
    bank_row = models.ForeignKey(ImportRow, on_delete=models.PROTECT, related_name="woo_payout_matches")
    processor = models.CharField(max_length=20)
    gross = models.DecimalField(max_digits=14, decimal_places=2)
    fee = models.DecimalField(max_digits=14, decimal_places=2)
    net = models.DecimalField(max_digits=14, decimal_places=2)
    evidence = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, related_name="created_woo_payout_matches")
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="undone_woo_payout_matches")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["order"], condition=models.Q(undone_at__isnull=True), name="unique_active_woo_order_payout"),
            models.UniqueConstraint(fields=["bank_row"], condition=models.Q(undone_at__isnull=True), name="unique_active_woo_bank_payout"),
        ]


class StripePaymentImport(models.Model):
    id = models.BigAutoField(primary_key=True)
    charge_id = models.CharField(max_length=180, unique=True)
    created_utc = models.DateTimeField()
    gross = models.DecimalField(max_digits=14, decimal_places=2)
    fee = models.DecimalField(max_digits=14, decimal_places=2)
    refunded = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3)
    payment_status = models.CharField(max_length=40)
    captured = models.BooleanField()
    payout_id = models.CharField(max_length=180, blank=True)
    woo_order_number = models.PositiveBigIntegerField(null=True, blank=True)
    customer_name = models.CharField(max_length=200, blank=True)
    customer_email = models.EmailField(max_length=254, blank=True)
    customer_reference = models.CharField(max_length=180, blank=True)
    description = models.CharField(max_length=500, blank=True)
    source_details = models.JSONField(default=dict)
    imported_at = models.DateTimeField(auto_now_add=True)
    imported_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, related_name="imported_stripe_payments")
    review_data = models.JSONField(default=dict, blank=True)
    review_history = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-created_utc", "-pk"]


class StripePayoutMatch(models.Model):
    payment = models.ForeignKey(StripePaymentImport, on_delete=models.PROTECT, related_name="payout_matches")
    bank_row = models.ForeignKey(ImportRow, on_delete=models.PROTECT, related_name="stripe_payout_matches")
    payout_id = models.CharField(max_length=180)
    gross = models.DecimalField(max_digits=14, decimal_places=2)
    fee = models.DecimalField(max_digits=14, decimal_places=2)
    net = models.DecimalField(max_digits=14, decimal_places=2)
    evidence = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, related_name="created_stripe_payout_matches")
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="undone_stripe_payout_matches")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["payment"], condition=models.Q(undone_at__isnull=True), name="unique_active_stripe_payment"),
            models.UniqueConstraint(fields=["payout_id"], condition=models.Q(undone_at__isnull=True), name="unique_active_stripe_payout"),
            models.UniqueConstraint(fields=["bank_row"], condition=models.Q(undone_at__isnull=True), name="unique_active_stripe_bank"),
        ]


class StripeGroupMatch(models.Model):
    payout_id = models.CharField(max_length=180)
    bank_row = models.ForeignKey(ImportRow, on_delete=models.PROTECT, related_name="stripe_group_matches")
    gross = models.DecimalField(max_digits=14, decimal_places=2)
    fee = models.DecimalField(max_digits=14, decimal_places=2)
    net = models.DecimalField(max_digits=14, decimal_places=2)
    evidence = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, related_name="created_stripe_groups")
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="undone_stripe_groups")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["payout_id"], condition=models.Q(undone_at__isnull=True), name="unique_active_stripe_group"),
            models.UniqueConstraint(fields=["bank_row"], condition=models.Q(undone_at__isnull=True), name="unique_active_stripe_group_bank"),
        ]


class StripeGroupAdjustment(models.Model):
    group = models.ForeignKey(StripeGroupMatch,on_delete=models.PROTECT,related_name="adjustment_members")
    adjustment = models.ForeignKey("StripeAdjustment",on_delete=models.PROTECT,related_name="settlement_memberships")
    amount = models.DecimalField(max_digits=14,decimal_places=2)
    fee = models.DecimalField(max_digits=14,decimal_places=2)
    net = models.DecimalField(max_digits=14,decimal_places=2)
    class Meta:
        constraints=[models.UniqueConstraint(fields=["group","adjustment"],name="unique_group_adjustment")]

class StripeGroupMember(models.Model):
    group = models.ForeignKey(StripeGroupMatch, on_delete=models.PROTECT, related_name="members")
    payment = models.ForeignKey(StripePaymentImport, on_delete=models.PROTECT, related_name="group_memberships")
    order = models.ForeignKey(WooOrderImport, on_delete=models.PROTECT, null=True, blank=True, related_name="stripe_group_memberships")
    gross = models.DecimalField(max_digits=14, decimal_places=2)
    fee = models.DecimalField(max_digits=14, decimal_places=2)
    net = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["group","payment"], name="unique_stripe_group_member")]


class StripeAdjustment(models.Model):
    balance_id = models.CharField(max_length=180, unique=True)
    refund_id = models.CharField(max_length=180, null=True, blank=True, unique=True)
    payment = models.ForeignKey(StripePaymentImport, null=True, blank=True, on_delete=models.PROTECT, related_name="adjustments")
    payout_id = models.CharField(max_length=180)
    day = models.DateField()
    kind = models.CharField(max_length=20, choices=[("refund","Customer refund"),("fee","Processor fee / credit")])
    artwork = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    shipping = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tax = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    fee = models.DecimalField(max_digits=14, decimal_places=2)
    net = models.DecimalField(max_digits=14, decimal_places=2)
    evidence = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey("auth.User", on_delete=models.PROTECT, related_name="stripe_adjustments")
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.PROTECT, related_name="voided_stripe_adjustments")
    void_reason = models.CharField(max_length=500, blank=True)


class ExistingWooSettlement(models.Model):
    order = models.OneToOneField(WooOrderImport,on_delete=models.PROTECT,related_name="existing_settlement")
    payout = models.OneToOneField(WooPayoutMatch,on_delete=models.PROTECT,related_name="existing_settlement")
    bank_row = models.OneToOneField(ImportRow,on_delete=models.PROTECT,related_name="existing_woo_settlement")
    journal_entry_id = models.PositiveBigIntegerField(unique=True)
    created_by = models.ForeignKey("auth.User",on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class PlaidSandboxItem(models.Model):
    """Only one simulated connection; never a production Item."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    item_id = models.CharField(max_length=255, unique=True)
    encrypted_token = models.TextField()
    cursor = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey("auth.User", on_delete=models.PROTECT)
    last_sync = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(id=1), name="one_plaid_sandbox_item")]


class PlaidSandboxAccount(models.Model):
    item = models.ForeignKey(PlaidSandboxItem, on_delete=models.CASCADE, related_name="accounts")
    external_id = models.CharField(max_length=255, unique=True)
    name = models.CharField(max_length=255)
    mask = models.CharField(max_length=4, blank=True)
    kind = models.CharField(max_length=40)
    subtype = models.CharField(max_length=40, blank=True)
    currency = models.CharField(max_length=10, blank=True)
    ledger_account_id = models.PositiveBigIntegerField(null=True, blank=True, unique=True)


class PlaidSandboxTransaction(models.Model):
    """Isolated source snapshot; no ImportRow or journal is written."""
    account = models.ForeignKey(PlaidSandboxAccount, on_delete=models.CASCADE, related_name="transactions")
    external_id = models.CharField(max_length=255, unique=True)
    date = models.DateField()
    description = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=10, blank=True)
    pending = models.BooleanField(default=False)
    removed = models.BooleanField(default=False)
    pending_transaction_id = models.CharField(max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class PlaidSandboxTransition(models.Model):
    """Explicit rehearsal start date tied to a specific simulated mapping."""
    account = models.OneToOneField(PlaidSandboxAccount,on_delete=models.CASCADE,related_name="transition")
    ledger_account_id = models.PositiveBigIntegerField()
    start_date = models.DateField()
    confirmed_by = models.ForeignKey("auth.User",on_delete=models.PROTECT)
    confirmed_at = models.DateTimeField(auto_now=True)


class PlaidSandboxDecision(models.Model):
    """Rehearsal only: never creates ImportRow or JournalEntry."""
    source = models.OneToOneField(PlaidSandboxTransaction,on_delete=models.PROTECT,related_name="decision")
    ledger_account_id = models.PositiveBigIntegerField()
    snapshot = models.JSONField()
    action = models.CharField(max_length=20)
    reason = models.CharField(max_length=500)
    actor = models.ForeignKey("auth.User",on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class PlaidProductionItem(models.Model):
    """Real connection, never shares Sandbox credentials, cursor or mappings."""
    id = models.PositiveSmallIntegerField(primary_key=True,default=1,editable=False)
    item_id = models.CharField(max_length=255,unique=True)
    encrypted_token = models.TextField()
    institution_id = models.CharField(max_length=100,blank=True)
    cursor = models.TextField(blank=True)
    created_by = models.ForeignKey("auth.User",on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    last_sync = models.DateTimeField(null=True,blank=True)

    class Meta:
        constraints=[models.CheckConstraint(condition=models.Q(id=1),name="one_plaid_production_item")]


class PlaidProductionAccount(models.Model):
    item = models.ForeignKey(PlaidProductionItem,on_delete=models.PROTECT,related_name="accounts")
    external_id = models.CharField(max_length=255,unique=True)
    name = models.CharField(max_length=255)
    mask = models.CharField(max_length=4,blank=True)
    kind = models.CharField(max_length=40)
    subtype = models.CharField(max_length=40,blank=True)
    currency = models.CharField(max_length=10,blank=True)
    available = models.BooleanField(default=True)
    ledger_account_id = models.PositiveBigIntegerField(null=True,blank=True,unique=True)
    start_date = models.DateField(null=True,blank=True)


class PlaidProductionTransaction(models.Model):
    account = models.ForeignKey(PlaidProductionAccount,on_delete=models.PROTECT,related_name="transactions")
    external_id = models.CharField(max_length=255,unique=True)
    date = models.DateField()
    description = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=14,decimal_places=2)
    currency = models.CharField(max_length=10,blank=True)
    pending = models.BooleanField(default=False)
    removed = models.BooleanField(default=False)
    pending_transaction_id = models.CharField(max_length=255,blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class PlaidProductionDecision(models.Model):
    source = models.OneToOneField(PlaidProductionTransaction,on_delete=models.PROTECT,related_name="decision")
    import_row = models.OneToOneField(ImportRow,on_delete=models.PROTECT,null=True,blank=True,related_name="plaid_production_decision")
    action = models.CharField(max_length=20)
    snapshot = models.JSONField()
    reason = models.CharField(max_length=500)
    actor = models.ForeignKey("auth.User",on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class StripeAPIRehearsalMatch(models.Model):
    """Evidence only, never a settlement or ledger posting authorization."""
    payout_id = models.CharField(max_length=180)
    bank_row = models.ForeignKey(ImportRow,on_delete=models.PROTECT,related_name="stripe_api_rehearsal_matches")
    snapshot = models.JSONField()
    created_by = models.ForeignKey("auth.User",on_delete=models.PROTECT,related_name="stripe_api_matches_created")
    created_at = models.DateTimeField(auto_now_add=True)
    undone_by = models.ForeignKey("auth.User",on_delete=models.PROTECT,null=True,blank=True,related_name="stripe_api_matches_undone")
    undone_at = models.DateTimeField(null=True,blank=True)
    undo_reason = models.CharField(max_length=500,blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["payout_id"],condition=models.Q(undone_at__isnull=True),name="unique_active_api_rehearsal_payout"),
            models.UniqueConstraint(fields=["bank_row"],condition=models.Q(undone_at__isnull=True),name="unique_active_api_rehearsal_bank"),
        ]


class StripeRetrievedSource(models.Model):
    """Durable source list evidence; never a posting or receipt authorization."""
    kind = models.CharField(max_length=12, choices=[("sale","Sale"),("payout","Payout")])
    external_id = models.CharField(max_length=180)
    created_day = models.DateField()
    summary = models.JSONField()
    first_retrieved_at = models.DateTimeField(auto_now_add=True)
    last_retrieved_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_day","-pk"]
        constraints = [models.UniqueConstraint(fields=["kind","external_id"],name="unique_stripe_retrieved_source")]


class StripeRetrievalRun(models.Model):
    """Successful retrieval history, including empty results."""
    kind = models.CharField(max_length=12, choices=[("sale","Sale"),("payout","Payout")])
    start_day = models.DateField(null=True,blank=True)
    end_day = models.DateField(null=True,blank=True)
    retrieved_count = models.PositiveIntegerField()
    new_count = models.PositiveIntegerField()
    has_more = models.BooleanField(default=False)
    actor = models.ForeignKey("auth.User",on_delete=models.PROTECT)
    completed_at = models.DateTimeField(auto_now_add=True)
