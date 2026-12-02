from django.db import migrations, models
import django.db.models.deletion
from django.conf import settings


class Migration(migrations.Migration):
    dependencies = [
        ("accounting_imports","0021_stripe_api_rehearsal_match"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(name="StripeRetrievedSource",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("kind",models.CharField(max_length=12,choices=[("sale","Sale"),("payout","Payout")])),
            ("external_id",models.CharField(max_length=180)),
            ("created_day",models.DateField()),
            ("summary",models.JSONField()),
            ("first_retrieved_at",models.DateTimeField(auto_now_add=True)),
            ("last_retrieved_at",models.DateTimeField(auto_now=True)),
        ],options={"ordering":["-created_day","-pk"],"constraints":[models.UniqueConstraint(fields=["kind","external_id"],name="unique_stripe_retrieved_source")]}),
        migrations.CreateModel(name="StripeRetrievalRun",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("kind",models.CharField(max_length=12,choices=[("sale","Sale"),("payout","Payout")])),
            ("start_day",models.DateField(null=True,blank=True)),
            ("end_day",models.DateField(null=True,blank=True)),
            ("retrieved_count",models.PositiveIntegerField()),
            ("new_count",models.PositiveIntegerField()),
            ("has_more",models.BooleanField(default=False)),
            ("completed_at",models.DateTimeField(auto_now_add=True)),
            ("actor",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to=settings.AUTH_USER_MODEL)),
        ]),
    ]
