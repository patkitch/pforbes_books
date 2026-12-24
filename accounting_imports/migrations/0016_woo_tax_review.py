from django.db import migrations,models

class Migration(migrations.Migration):
    dependencies=[("accounting_imports","0015_existingwoosettlement")]
    operations=[migrations.AddField(model_name="wooorderimport",name="tax_review",field=models.JSONField(default=dict,blank=True))]
