"""Restricted table browser for accounting models, not a database editing console."""
from django.apps import apps
from django.contrib import admin
from django.db import models

APP_LABELS=("accounting","accounting_contacts","accounting_imports","accounting_profile")
# Never expose stored bank authorization material, even to a superuser.
HIDDEN={"encrypted_token","cursor","access_token","refresh_token","secret","password","api_key"}

class AccountingReadOnlyAdmin(admin.ModelAdmin):
    actions=None
    list_per_page=50
    show_full_result_count=False

    def has_module_permission(self,request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self,request,obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self,request):return False
    def has_change_permission(self,request,obj=None):return False
    def has_delete_permission(self,request,obj=None):return False

    def get_fields(self,request,obj=None):
        return [f.name for f in self.model._meta.fields if f.name not in HIDDEN]

    def get_readonly_fields(self,request,obj=None):
        return self.get_fields(request,obj)

    def get_list_display(self,request):
        safe=[f.name for f in self.model._meta.fields if f.name not in HIDDEN and not f.primary_key and not isinstance(f,(models.JSONField,models.TextField,models.BinaryField,models.FileField))]
        return (self.model._meta.pk.name,*safe[:5])

    def get_search_fields(self,request):
        return tuple(f.name for f in self.model._meta.fields if f.name not in HIDDEN and isinstance(f,models.CharField) and not any(x in f.name.lower() for x in ("token","secret","password","key")))

    def get_queryset(self,request):
        return super().get_queryset(request).defer(*[f.name for f in self.model._meta.fields if f.name in HIDDEN])

class RestrictedAccountingSite(admin.AdminSite):
    site_header="P. Forbes Books — Database Administration"
    site_title="Accounting Administration"
    index_title="Accounting database records"
    site_url="/accounting/"

    def has_permission(self,request):
        return request.user.is_active and request.user.is_superuser

site=RestrictedAccountingSite(name="accounting_admin")

for label in APP_LABELS:
    for model in apps.get_app_config(label).get_models():
        site.register(model,AccountingReadOnlyAdmin)
