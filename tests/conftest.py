"""Shared pytest fixtures for the Artikate backend assessment."""
from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from django.core import mail
from django.test.utils import CaptureQueriesContext

from orders.models import Customer, Order, OrderItem, Product


# ---------------------------------------------------------------------------
# Section 1: orders fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def orders_data() -> dict[str, Any]:
    """Create a small but representative dataset for the N+1 demo.

    5 customers, 5 products, 20 orders with 3 items each -> enough to make
    the slow path issue >100 queries while the fast path stays at ~3.
    """
    customers = [
        Customer.objects.create(name=f"Customer {i}", email=f"c{i}@example.com")
        for i in range(5)
    ]
    products = [
        Product.objects.create(sku=f"SKU-{i:03d}", name=f"Product {i}", price=Decimal("10.00"))
        for i in range(5)
    ]
    for o in range(20):
        order = Order.objects.create(customer=customers[o % 5])
        for p in products[:3]:
            OrderItem.objects.create(
                order=order, product=p, quantity=2, unit_price=p.price
            )
    return {"customers": customers, "products": products, "order_count": 20}


@pytest.fixture
def capture_queries() -> type[CaptureQueriesContext]:
    """Expose the query-capture context manager to tests."""
    return CaptureQueriesContext


# ---------------------------------------------------------------------------
# Section 2: email queue fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def locmem_mail() -> Iterator[list[Any]]:
    """Provide the Django locmem outbox and clear it between tests."""
    mail.outbox = []
    yield mail.outbox
    mail.outbox = []


@pytest.fixture
def reset_rate_limiter() -> Iterator[None]:
    """Reset the Redis token bucket before and after each rate-limit test."""
    try:
        from email_queue.rate_limiter import get_limiter

        get_limiter().reset()
    except Exception:  # pragma: no cover - Redis may be absent in CI
        pass
    yield
    try:
        from email_queue.rate_limiter import get_limiter

        get_limiter().reset()
    except Exception:  # pragma: no cover
        pass


# ---------------------------------------------------------------------------
# Section 3: tenants fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def tenants(db) -> dict[str, Any]:
    """Create two tenants with a few orders each."""
    from tenants.models import Order as TenantOrder
    from tenants.models import Tenant
    from tenants.context import tenant_context

    acme = Tenant.objects.create(name="Acme", slug="acme")
    globex = Tenant.objects.create(name="Globex", slug="globex")

    with tenant_context(acme):
        TenantOrder.objects.create(reference="A-1", total=Decimal("10.00"))
        TenantOrder.objects.create(reference="A-2", total=Decimal("20.00"))

    with tenant_context(globex):
        TenantOrder.objects.create(reference="G-1", total=Decimal("30.00"))

    return {"acme": acme, "globex": globex}
