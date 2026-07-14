"""URL routes for the tenants application.

A small read-only endpoint to demonstrate scoping in an HTTP context.
"""
from __future__ import annotations

from django.http import JsonResponse
from django.urls import path
from django.views.decorators.http import require_GET

from tenants.context import get_current_tenant
from tenants.models import Order


@require_GET
def tenant_orders(request) -> JsonResponse:
    """Return the orders visible to the current tenant.

    Because ``Order.objects`` is the tenant-scoped manager, this view only
    ever returns the current tenant's orders -- no manual filtering needed.
    """
    tenant = get_current_tenant()
    if tenant is None:
        return JsonResponse({"error": "No tenant context"}, status=400)
    orders = [
        {"id": o.pk, "reference": o.reference, "total": str(o.total)}
        for o in Order.objects.all()
    ]
    return JsonResponse({"tenant": tenant.slug, "orders": orders, "count": len(orders)})


app_name = "tenants"
urlpatterns = [
    path("orders/", tenant_orders, name="tenant-orders"),
]
