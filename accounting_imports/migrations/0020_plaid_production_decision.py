from django.db import migrations,models
from django.conf import settings
import django.db.models.deletion
class Migration(migrations.Migration):
    dependencies=[("accounting_imports","0019_plaid_production"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[migrations.CreateModel(name="PlaidProductionDecision",fields=[
        ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
        ("action",models.CharField(max_length=20)),
        ("snapshot",models.JSONField()),
        ("reason",models.CharField(max_length=500)),
        ("created_at",models.DateTimeField(auto_now_add=True)),
        ("actor",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to=settings.AUTH_USER_MODEL)),
        ("source",models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,related_name="decision",to="accounting_imports.plaidproductiontransaction")),
        ("import_row",models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,null=True,blank=True,related_name="plaid_production_decision",to="accounting_imports.importrow")),
    ])]
