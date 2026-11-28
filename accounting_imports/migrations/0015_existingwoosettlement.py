from django.db import migrations, models
import django.db.models.deletion
from django.conf import settings

class Migration(migrations.Migration):
    dependencies=[("accounting_imports","0014_stripegroupadjustment"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[migrations.CreateModel(name="ExistingWooSettlement",fields=[
        ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
        ("journal_entry_id",models.PositiveBigIntegerField(unique=True)),
        ("created_at",models.DateTimeField(auto_now_add=True)),
        ("created_by",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to=settings.AUTH_USER_MODEL)),
        ("order",models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,related_name="existing_settlement",to="accounting_imports.wooorderimport")),
        ("payout",models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,related_name="existing_settlement",to="accounting_imports.woopayoutmatch")),
        ("bank_row",models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,related_name="existing_woo_settlement",to="accounting_imports.importrow")),
    ])]
