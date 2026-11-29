from django.db import migrations, models
import django.db.models.deletion
from django.conf import settings

class Migration(migrations.Migration):
    dependencies = [
        ("accounting_imports","0016_woo_tax_review"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("accounting","0001_initial"),
    ]
    operations = [
        migrations.CreateModel(name="PlaidSandboxItem",fields=[
            ("id",models.PositiveSmallIntegerField(primary_key=True,default=1,editable=False,serialize=False)),
            ("item_id",models.CharField(max_length=255,unique=True)),
            ("encrypted_token",models.TextField()),
            ("cursor",models.TextField(blank=True)),
            ("created_at",models.DateTimeField(auto_now_add=True)),
            ("last_sync",models.DateTimeField(null=True,blank=True)),
            ("created_by",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to=settings.AUTH_USER_MODEL)),
        ],options={"constraints":[models.CheckConstraint(condition=models.Q(id=1),name="one_plaid_sandbox_item")]}),
        migrations.CreateModel(name="PlaidSandboxAccount",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("external_id",models.CharField(max_length=255,unique=True)),
            ("name",models.CharField(max_length=255)),
            ("mask",models.CharField(max_length=4,blank=True)),
            ("kind",models.CharField(max_length=40)),
            ("subtype",models.CharField(max_length=40,blank=True)),
            ("currency",models.CharField(max_length=10,blank=True)),
            ("item",models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name="accounts",to="accounting_imports.plaidsandboxitem")),
            ("ledger_account",models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,null=True,blank=True,to="accounting.account")),
        ]),
        migrations.CreateModel(name="PlaidSandboxTransaction",fields=[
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
            ("account",models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name="transactions",to="accounting_imports.plaidsandboxaccount")),
        ]),
    ]
