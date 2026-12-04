from django.db import migrations,models
import django.db.models.deletion

def seed(apps,schema_editor):
    apps.get_model("accounting_profile","PeriodControl").objects.get_or_create(pk=1)

class Migration(migrations.Migration):
    dependencies=[("accounting_profile","0003_accountingsettings")]
    operations=[
        migrations.CreateModel(name="PeriodControl",fields=[("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),("closed_through",models.DateField(null=True,blank=True))]),
        migrations.CreateModel(name="PeriodControlEvent",fields=[("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),("previous",models.DateField(null=True,blank=True)),("current",models.DateField(null=True,blank=True)),("reason",models.TextField()),("actor",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to="auth.user")),("created_at",models.DateTimeField(auto_now_add=True))]),
        migrations.CreateModel(name="StatementReview",fields=[("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),("account_id",models.PositiveBigIntegerField()),("start",models.DateField()),("end",models.DateField()),("snapshot",models.JSONField()),("evidence",models.TextField()),("actor",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to="auth.user")),("created_at",models.DateTimeField(auto_now_add=True))]),
        migrations.RunPython(seed,migrations.RunPython.noop),
    ]
