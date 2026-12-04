from django.db import migrations,models
import django.db.models.deletion
class Migration(migrations.Migration):
    dependencies=[("accounting_profile","0004_period_and_statement_review")]
    operations=[
        migrations.CreateModel(name="TaxJurisdictionRate",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("state",models.CharField(choices=[("KS","Kansas"),("MO","Missouri")],max_length=2)),
            ("county",models.CharField(max_length=100)),("city",models.CharField(blank=True,max_length=100)),
            ("code",models.CharField(max_length=40)),("special_district",models.CharField(blank=True,max_length=160)),
            ("effective_from",models.DateField()),
            *[(name,models.DecimalField(max_digits=7,decimal_places=4)) for name in ("state_rate","county_rate","city_rate","district_rate")],
            ("evidence",models.TextField()),("verified_at",models.DateTimeField(auto_now_add=True)),
            ("verified_by",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to="auth.user")),
        ],options={"ordering":["state","county","city","code","-effective_from"],"constraints":[models.UniqueConstraint(fields=["state","code","effective_from"],name="unique_tax_rate_version")]}),
        migrations.CreateModel(name="TaxSaleAllocation",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("journal_id",models.PositiveBigIntegerField(unique=True)),("snapshot",models.JSONField()),("evidence",models.TextField()),
            ("created_at",models.DateTimeField(auto_now_add=True)),
            ("actor",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to="auth.user")),
            ("rate",models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,to="accounting_profile.taxjurisdictionrate")),
        ])
    ]
