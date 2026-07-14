"""Root URL configuration for the Artikate backend assessment."""
from __future__ import annotations

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/orders/", include("orders.urls")),
    path("api/email/", include("email_queue.urls")),
    path("api/tenants/", include("tenants.urls")),
    path("silk/", include("silk.urls", namespace="silk")),
]
