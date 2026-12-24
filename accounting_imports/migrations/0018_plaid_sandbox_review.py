from django.db import migrations,models
import django.db.models.deletion
from django.conf import settings

class Migration(migrations.Migration):
    dependencies=[("accounting_imports","0017_plaid_sandbox"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name="PlaidSandboxTransition",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("ledger_account_id",models.PositiveBigIntegerField()),
            ("start_date",models.DateField()),
            ("confirmed_at",models.DateTimeField(auto_now=True)),
            ("account",models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,related_name="transition",to="accounting_imports.plaidsandboxaccount")),
            ("confirmed_by",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.CreateModel(name="PlaidSandboxDecision",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("ledger_account_id",models.PositiveBigIntegerField()),
            ("snapshot",models.JSONField()),
            ("action",models.CharField(max_length=20)),
            ("reason",models.CharField(max_length=500)),
            ("created_at",models.DateTimeField(auto_now_add=True)),
            ("source",models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,related_name="decision",to="accounting_imports.plaidsandboxtransaction")),
            ("actor",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to=settings.AUTH_USER_MODEL)),
        ]),
    ]
