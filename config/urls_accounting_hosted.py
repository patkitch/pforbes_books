from django.contrib import admin
from django.urls import include,path
from django.views.generic import RedirectView
urlpatterns=[
    path("",RedirectView.as_view(url="/accounting/",permanent=False)),
    path("admin/",admin.site.urls),
    path("accounting/",include("accounting.urls")),
]
