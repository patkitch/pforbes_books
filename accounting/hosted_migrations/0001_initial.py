from decimal import Decimal
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion as deletion

def id_field():
    return models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")

class Migration(migrations.Migration):
    initial=True
    dependencies=[migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name="Account",fields=[
            ("id",id_field()),
            ("number",models.CharField(max_length=4,unique=True)),
            ("name",models.CharField(max_length=180)),
            ("account_type",models.CharField(max_length=20,choices=[("asset","Asset"),("liability","Liability"),("equity","Equity"),("income","Income"),("cogs","Cost of Goods Sold"),("expense","Operating Expense"),("other_income","Other Income"),("other_expense","Other Expense")])),
            ("normal_balance",models.CharField(max_length=6,choices=[("debit","Debit"),("credit","Credit")],blank=True,default="")),
            ("detail_type",models.CharField(max_length=120,blank=True)),
            ("parent",models.ForeignKey("accounting.account",on_delete=deletion.PROTECT,null=True,blank=True,related_name="children")),
            ("is_active",models.BooleanField(default=True)),
            ("memo",models.TextField(blank=True)),
        ],options={"ordering":["number","name"]}),
        migrations.CreateModel(name="JournalEntry",fields=[
            ("id",id_field()),("date",models.DateField()),
            ("payee",models.CharField(max_length=200,blank=True)),("description",models.CharField(max_length=255,blank=True)),("memo",models.TextField(blank=True)),
            ("source",models.CharField(max_length=80,default="manual")),("source_reference",models.CharField(max_length=180,blank=True)),
            ("status",models.CharField(max_length=12,choices=[("draft","Draft"),("posted","Posted"),("reversed","Reversed")],default="draft")),
            ("created_at",models.DateTimeField(auto_now_add=True)),("posted_at",models.DateTimeField(null=True,blank=True)),
            ("created_by",models.ForeignKey(settings.AUTH_USER_MODEL,null=True,blank=True,on_delete=deletion.SET_NULL)),
            ("reversed_by_entry",models.OneToOneField("accounting.journalentry",null=True,blank=True,on_delete=deletion.PROTECT,related_name="reverses_entry")),
        ],options={"ordering":["-date","-id"],"constraints":[models.UniqueConstraint(fields=["source","source_reference"],condition=~models.Q(source_reference=""),name="accounting_unique_source_reference")]}),
        migrations.CreateModel(name="JournalLine",fields=[
            ("id",id_field()),("entry",models.ForeignKey("accounting.journalentry",related_name="lines",on_delete=deletion.PROTECT)),
            ("account",models.ForeignKey("accounting.account",related_name="journal_lines",on_delete=deletion.PROTECT)),
            ("debit",models.DecimalField(max_digits=14,decimal_places=2,default=Decimal("0.00"))),("credit",models.DecimalField(max_digits=14,decimal_places=2,default=Decimal("0.00"))),
            ("memo",models.CharField(max_length=255,blank=True)),
        ],options={"ordering":["id"],"constraints":[models.CheckConstraint(condition=models.Q(debit__gt=0,credit=0)|models.Q(credit__gt=0,debit=0),name="accounting_one_positive_side")]}),
        migrations.CreateModel(name="AuditEvent",fields=[
            ("id",id_field()),("entry",models.ForeignKey("accounting.journalentry",related_name="audit_events",on_delete=deletion.PROTECT)),
            ("action",models.CharField(max_length=40)),("note",models.TextField(blank=True)),("actor",models.ForeignKey(settings.AUTH_USER_MODEL,null=True,blank=True,on_delete=deletion.SET_NULL)),("created_at",models.DateTimeField(auto_now_add=True)),
        ],options={"ordering":["created_at","id"]}),
        migrations.CreateModel(name="SalesTaxRecord",fields=[
            ("id",id_field()),("sale_date",models.DateField()),("source",models.CharField(max_length=15,choices=[("stripe","Stripe / WooCommerce"),("cash","Cash sale"),("gallery","Gallery-managed"),("other","Other")])),
            ("jurisdiction",models.CharField(max_length=160,blank=True)),("sale_amount",models.DecimalField(max_digits=14,decimal_places=2)),
            ("taxable_amount",models.DecimalField(max_digits=14,decimal_places=2,default=Decimal("0.00"))),("tax_collected",models.DecimalField(max_digits=14,decimal_places=2,default=Decimal("0.00"))),
            ("tax_rate",models.DecimalField(max_digits=8,decimal_places=4,null=True,blank=True)),
            ("authority",models.ForeignKey("accounting.account",on_delete=deletion.PROTECT,related_name="sales_tax_records",null=True,blank=True)),
            ("journal_entry",models.OneToOneField("accounting.journalentry",on_delete=deletion.PROTECT,related_name="sales_tax_record",null=True,blank=True)),("memo",models.TextField(blank=True)),
        ],options={"ordering":["-sale_date","-pk"]}),
        migrations.CreateModel(name="SalesTaxPayment",fields=[
            ("id",id_field()),("authority",models.ForeignKey("accounting.account",on_delete=deletion.PROTECT,related_name="tax_payments")),
            ("quarter",models.PositiveSmallIntegerField()),("year",models.PositiveSmallIntegerField()),("paid_on",models.DateField()),("amount",models.DecimalField(max_digits=14,decimal_places=2)),
            ("bank_account",models.ForeignKey("accounting.account",on_delete=deletion.PROTECT,related_name="tax_payments_from")),
            ("memo",models.TextField(blank=True)),("journal_entry",models.OneToOneField("accounting.journalentry",on_delete=deletion.PROTECT,null=True,blank=True,related_name="sales_tax_payment")),
        ],options={"ordering":["-year","-quarter","-paid_on","-pk"]}),
    ]
