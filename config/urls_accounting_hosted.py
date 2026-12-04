from django.contrib import admin
from accounting.database_admin import site as accounting_admin_site
from django.urls import include,path
from django.views.generic import RedirectView
urlpatterns=[
    path("",RedirectView.as_view(url="/accounting/",permanent=False)),
    path("admin/",admin.site.urls),
    path("database-admin/",accounting_admin_site.urls),
    path("accounting/",include("accounting.urls")),
]
