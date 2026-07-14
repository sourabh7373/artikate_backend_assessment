"""Tests for Section 3: multi-tenant data isolation.

These tests prove:

* Tenant A never sees Tenant B's orders,
* ``objects.all()`` is automatically scoped (no manual filter),
* the raw manager bypass is explicit and separate,
* the contextvar is reset after a context exits (no leakage),
* the middleware extracts the tenant from the ``X-Tenant-ID`` header.
"""
from __future__ import annotations

import pytest

from tenants.context import get_current_tenant, tenant_context
from tenants.models import Order, Tenant


pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Context isolation
# ---------------------------------------------------------------------------
def test_no_tenant_returns_all(tenants) -> None:
    """With no tenant in the context, the scoped manager returns nothing.

    This is the safe default: if a developer forgets to set the tenant they
    get an empty queryset rather than a cross-tenant leak.
    """
    assert get_current_tenant() is None
    assert Order.objects.count() == 0


def test_tenant_a_only_sees_own_orders(tenants) -> None:
    """Tenant A's context should only return Acme's orders."""
    with tenant_context(tenants["acme"]):
        refs = {o.reference for o in Order.objects.all()}
    assert refs == {"A-1", "A-2"}


def test_tenant_b_only_sees_own_orders(tenants) -> None:
    """Tenant B's context should only return Globex's orders."""
    with tenant_context(tenants["globex"]):
        refs = {o.reference for o in Order.objects.all()}
    assert refs == {"G-1"}


def test_tenant_a_never_sees_tenant_b(tenants) -> None:
    """Acme must never see Globex's order G-1."""
    with tenant_context(tenants["acme"]):
        assert not Order.objects.filter(reference="G-1").exists()


def test_context_is_reset_after_exit(tenants) -> None:
    """The tenant must be cleared when the context manager exits."""
    with tenant_context(tenants["acme"]):
        assert get_current_tenant() == tenants["acme"]
    assert get_current_tenant() is None


def test_nested_contexts_restore_previous(tenants) -> None:
    """Nested contexts should restore the outer tenant on exit."""
    with tenant_context(tenants["acme"]):
        with tenant_context(tenants["globex"]):
            assert get_current_tenant() == tenants["globex"]
        assert get_current_tenant() == tenants["acme"]
    assert get_current_tenant() is None


# ---------------------------------------------------------------------------
# Manager scoping
# ---------------------------------------------------------------------------
def test_objects_all_is_scoped(tenants) -> None:
    """``objects.all()`` must be scoped to the current tenant."""
    with tenant_context(tenants["acme"]):
        assert Order.objects.all().count() == 2
    with tenant_context(tenants["globex"]):
        assert Order.objects.all().count() == 1


def test_objects_filter_is_scoped(tenants) -> None:
    """``objects.filter()`` must also be scoped."""
    with tenant_context(tenants["acme"]):
        assert Order.objects.filter(reference__startswith="A").count() == 2
        assert Order.objects.filter(reference__startswith="G").count() == 0


def test_objects_get_is_scoped(tenants) -> None:
    """``objects.get()`` must be scoped (raises DoesNotExist for other tenant)."""
    with tenant_context(tenants["acme"]):
        assert Order.objects.get(reference="A-1").reference == "A-1"
        with pytest.raises(Order.DoesNotExist):
            Order.objects.get(reference="G-1")


def test_raw_manager_bypass_is_explicit(tenants) -> None:
    """``objects_raw`` should return all rows regardless of tenant."""
    # No tenant context -> scoped manager returns nothing.
    assert Order.objects.count() == 0
    # Raw manager returns everything.
    assert Order.objects_raw.all().count() == 3


def test_raw_all_method_bypass_is_explicit(tenants) -> None:
    """``objects.raw_all()`` should also return all rows."""
    assert Order.objects.raw_all().count() == 3


def test_bulk_create_assigns_current_tenant(tenants) -> None:
    """``bulk_create`` should auto-assign the current tenant."""
    with tenant_context(tenants["acme"]):
        Order.objects.bulk_create(
            [Order(reference="A-3", total=0), Order(reference="A-4", total=0)]
        )
    assert Order.objects_raw.get(reference="A-3").tenant == tenants["acme"]
    assert Order.objects_raw.get(reference="A-4").tenant == tenants["acme"]


def test_create_assigns_current_tenant(tenants) -> None:
    """``create`` should auto-assign the current tenant."""
    with tenant_context(tenants["globex"]):
        Order.objects.create(reference="G-2", total=0)
    assert Order.objects_raw.get(reference="G-2").tenant == tenants["globex"]


# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------
def test_middleware_sets_tenant_from_header(client, tenants) -> None:
    """The middleware should activate the tenant from X-Tenant-ID."""
    response = client.get("/api/tenants/orders/", HTTP_X_TENANT_ID="acme")
    assert response.status_code == 200
    body = response.json()
    assert body["tenant"] == "acme"
    assert body["count"] == 2


def test_middleware_isolates_tenants_via_header(client, tenants) -> None:
    """Different headers should yield different scoped results."""
    r_acme = client.get("/api/tenants/orders/", HTTP_X_TENANT_ID="acme")
    r_globex = client.get("/api/tenants/orders/", HTTP_X_TENANT_ID="globex")
    assert r_acme.json()["tenant"] == "acme"
    assert r_globex.json()["tenant"] == "globex"
    assert {o["reference"] for o in r_acme.json()["orders"]} == {"A-1", "A-2"}
    assert {o["reference"] for o in r_globex.json()["orders"]} == {"G-1"}


def test_middleware_no_tenant_returns_400(client, tenants) -> None:
    """Without a tenant header the view should return 400."""
    response = client.get("/api/tenants/orders/")
    assert response.status_code == 400


def test_middleware_unknown_tenant_returns_400(client, tenants) -> None:
    """An unknown tenant slug should result in no tenant (400 from view)."""
    response = client.get("/api/tenants/orders/", HTTP_X_TENANT_ID="nonexistent")
    assert response.status_code == 400


def test_middleware_does_not_leak_tenant_between_requests(client, tenants) -> None:
    """A request with a tenant must not leak into a subsequent request."""
    client.get("/api/tenants/orders/", HTTP_X_TENANT_ID="acme")
    # Second request without a header should see no tenant.
    response = client.get("/api/tenants/orders/")
    assert response.status_code == 400


def test_middleware_subdomain_resolution(client, tenants) -> None:
    """The middleware should resolve the tenant from a subdomain."""
    response = client.get(
        "/api/tenants/orders/",
        HTTP_HOST="acme.example.com",
    )
    assert response.status_code == 200
    assert response.json()["tenant"] == "acme"
