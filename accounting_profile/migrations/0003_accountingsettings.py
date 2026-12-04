from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("accounting_profile", "0002_profile_sections")]
    operations = [
        migrations.CreateModel(name="AccountingSettings", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("working_year", models.PositiveSmallIntegerField(default=2027)),
            ("accounting_method", models.CharField(choices=[("cash","Cash basis"),("accrual","Accrual")], default="cash", max_length=10)),
            ("posting_mapping", models.JSONField(blank=True, default=dict)),
        ])
    ]
