from django.db import migrations,models
from django.conf import settings
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies=[("accounting_imports","0018_plaid_sandbox_review"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name="PlaidProductionItem",fields=[
            ("id",models.PositiveSmallIntegerField(primary_key=True,default=1,editable=False,serialize=False)),
            ("item_id",models.CharField(max_length=255,unique=True)),
            ("encrypted_token",models.TextField()),
            ("institution_id",models.CharField(max_length=100,blank=True)),
            ("cursor",models.TextField(blank=True)),
            ("created_at",models.DateTimeField(auto_now_add=True)),
            ("last_sync",models.DateTimeField(null=True,blank=True)),
            ("created_by",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to=settings.AUTH_USER_MODEL)),
        ],options={"constraints":[models.CheckConstraint(condition=models.Q(id=1),name="one_plaid_production_item")]}),
        migrations.CreateModel(name="PlaidProductionAccount",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("external_id",models.CharField(max_length=255,unique=True)),
            ("name",models.CharField(max_length=255)),
            ("mask",models.CharField(max_length=4,blank=True)),
            ("kind",models.CharField(max_length=40)),
            ("subtype",models.CharField(max_length=40,blank=True)),
            ("currency",models.CharField(max_length=10,blank=True)),
            ("available",models.BooleanField(default=True)),
            ("ledger_account_id",models.PositiveBigIntegerField(null=True,blank=True,unique=True)),
            ("start_date",models.DateField(null=True,blank=True)),
            ("item",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name="accounts",to="accounting_imports.plaidproductionitem")),
        ]),
        migrations.CreateModel(name="PlaidProductionTransaction",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("external_id",models.CharField(max_length=255,unique=True)),
            ("date",models.DateField()),
            ("description",models.CharField(max_length=255)),
            ("amount",models.DecimalField(max_digits=14,decimal_places=2)),
            ("currency",models.CharField(max_length=10,blank=True)),
            ("pending",models.BooleanField(default=False)),
            ("removed",models.BooleanField(default=False)),
            ("pending_transaction_id",models.CharField(max_length=255,blank=True)),
            ("updated_at",models.DateTimeField(auto_now=True)),
            ("account",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name="transactions",to="accounting_imports.plaidproductionaccount")),
        ]),
    ]
