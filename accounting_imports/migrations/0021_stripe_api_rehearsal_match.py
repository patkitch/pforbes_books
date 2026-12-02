from django.db import migrations, models
import django.db.models.deletion
from django.conf import settings


class Migration(migrations.Migration):
    dependencies = [
        ("accounting_imports", "0020_plaid_production_decision"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="StripeAPIRehearsalMatch",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("payout_id", models.CharField(max_length=180)),
                ("snapshot", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("undone_at", models.DateTimeField(null=True, blank=True)),
                ("undo_reason", models.CharField(max_length=500, blank=True)),
                ("bank_row", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="stripe_api_rehearsal_matches", to="accounting_imports.importrow")),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="stripe_api_matches_created", to=settings.AUTH_USER_MODEL)),
                ("undone_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="stripe_api_matches_undone", to=settings.AUTH_USER_MODEL, null=True, blank=True)),
            ],
            options={"constraints":[
                models.UniqueConstraint(fields=["payout_id"],condition=models.Q(undone_at__isnull=True),name="unique_active_api_rehearsal_payout"),
                models.UniqueConstraint(fields=["bank_row"],condition=models.Q(undone_at__isnull=True),name="unique_active_api_rehearsal_bank"),
            ]},
        ),
    ]
