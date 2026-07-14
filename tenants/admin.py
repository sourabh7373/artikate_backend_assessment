"""Admin configuration for the tenants application.

The admin uses the *unscoped* ``objects_raw`` manager so superusers can see
all tenants' orders.  Regular application code uses the scoped ``objects``
manager.
"""
from __future__ import annotations

from django.contrib import admin

from tenants.models import Order, Tenant


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("reference", "tenant", "total", "created_at")
    list_filter = ("tenant",)
    search_fields = ("reference",)
    list_select_related = ("tenant",)

    def get_queryset(self, request):  # type: ignore[no-untyped-def]
        """Use the unscoped manager so admins see every tenant's orders."""
        return Order.objects_raw.all()
