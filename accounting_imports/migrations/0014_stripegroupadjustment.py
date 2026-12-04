from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies=[("accounting_imports","0013_importrow_posted")]
    operations=[migrations.CreateModel(name="StripeGroupAdjustment",fields=[
        ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
        ("amount",models.DecimalField(max_digits=14,decimal_places=2)),
        ("fee",models.DecimalField(max_digits=14,decimal_places=2)),
        ("net",models.DecimalField(max_digits=14,decimal_places=2)),
        ("group",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name="adjustment_members",to="accounting_imports.stripegroupmatch")),
        ("adjustment",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name="settlement_memberships",to="accounting_imports.stripeadjustment")),
    ],options={"constraints":[models.UniqueConstraint(fields=("group","adjustment"),name="unique_group_adjustment")]})]
