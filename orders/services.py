"""Order summary services.

This module contains two implementations of the same business operation:

* :func:`build_summary_slow` -- the *intentionally broken* version that
  demonstrates the N+1 query problem.  It loops over orders and accesses
  ``customer``, ``items`` and ``product`` relations inside the loop, forcing
  Django to issue one query per access.

* :func:`build_summary_fast` -- the optimised version that uses
  ``select_related`` (for FK joins), ``prefetch_related`` (for reverse FK),
  ``annotate`` (per-order aggregates) and ``aggregate`` (global totals) to
  collapse the work into a handful of queries regardless of row count.

Both functions return the same data shape so the tests can assert equivalence.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from django.db import connection, models
from django.db.models import Count, F, Sum

from orders.models import Order

logger = logging.getLogger(__name__)


def _line_total(item: Any) -> Decimal:
    """Return ``quantity * unit_price`` for a single order item."""
    return (Decimal(item.quantity) * Decimal(item.unit_price)).quantize(Decimal("0.01"))


def build_summary_slow() -> dict[str, Any]:
    """Build the order summary the *wrong* way (N+1 queries).

    For every order we touch ``order.customer`` (1 query), ``order.items``
    (1 query) and, for every item, ``item.product`` (1 query each).  With
    ``O`` orders and an average of ``I`` items per order the query count is
    roughly ``1 + O + O*I + O*I`` which explodes linearly with the data set.

    Returns:
        A dictionary with ``orders`` (list of per-order dicts) and ``totals``.
    """
    orders_qs = Order.objects.all()  # 1 query for the orders themselves

    order_summaries: list[dict[str, Any]] = []
    grand_total = Decimal("0.00")
    total_items = 0

    for order in orders_qs:  # noqa: B007 - intentional iteration
        # N queries: one per order to fetch the customer.
        customer = order.customer
        # N queries: one per order to fetch its items.
        items = list(order.items.all())
        line_items: list[dict[str, Any]] = []
        order_total = Decimal("0.00")
        for item in items:
            # N*I queries: one per item to fetch the product.
            product = item.product
            total = _line_total(item)
            order_total += total
            line_items.append(
                {
                    "product": product.name,
                    "sku": product.sku,
                    "quantity": item.quantity,
                    "unit_price": str(item.unit_price),
                    "line_total": str(total),
                }
            )
        total_items += len(items)
        grand_total += order_total
        order_summaries.append(
            {
                "id": order.pk,
                "status": order.status,
                "customer": customer.name,
                "customer_email": customer.email,
                "item_count": len(items),
                "order_total": str(order_total),
                "items": line_items,
            }
        )

    return {
        "orders": order_summaries,
        "totals": {
            "order_count": len(order_summaries),
            "item_count": total_items,
            "grand_total": str(grand_total),
        },
    }


def build_summary_fast() -> dict[str, Any]:
    """Build the order summary the *right* way (constant query count).

    Strategy
    --------
    * ``select_related("customer")`` -- JOINs the customer table so
      ``order.customer`` is already populated (no extra query).
    * ``prefetch_related(Prefetch("items", queryset=items_with_product))`` --
      fetches all items for *all* orders in a single secondary query, and
      each item's product is JOINed in via a nested ``select_related``.
    * ``annotate(item_count=Count("items"), order_total=Sum(...))`` --
      computes per-order aggregates in the main query so we don't need to
      iterate items just to count or sum them.
    * ``aggregate(...)`` -- computes the global totals in one extra query.

    The total number of queries is **3** (orders+customer, items+product,
    global aggregate) regardless of how many orders exist.

    Returns:
        A dictionary with ``orders`` (list of per-order dicts) and ``totals``.
    """
    from orders.models import OrderItem

    items_with_product = OrderItem.objects.select_related("product")

    orders_qs = (
        Order.objects.select_related("customer")
        .prefetch_related(
            models.Prefetch("items", queryset=items_with_product, to_attr="prefetched_items")
        )
        .annotate(
            item_count=Count("items"),
            order_total=Sum(F("items__quantity") * F("items__unit_price")),
        )
    )

    order_summaries: list[dict[str, Any]] = []
    grand_total = Decimal("0.00")
    total_items = 0

    for order in orders_qs:  # noqa: B007 - iteration over prefetched data
        # ``order.customer`` is already loaded via the JOIN -- no query.
        customer = order.customer
        # ``order.prefetched_items`` is populated by prefetch_related -- no query.
        line_items: list[dict[str, Any]] = []
        for item in order.prefetched_items:
            # ``item.product`` is already loaded via the nested select_related.
            product = item.product
            total = _line_total(item)
            line_items.append(
                {
                    "product": product.name,
                    "sku": product.sku,
                    "quantity": item.quantity,
                    "unit_price": str(item.unit_price),
                    "line_total": str(total),
                }
            )
        # ``order.item_count`` and ``order.order_total`` come from annotate().
        order_total = Decimal(order.order_total or 0).quantize(Decimal("0.01"))
        total_items += order.item_count
        grand_total += order_total
        order_summaries.append(
            {
                "id": order.pk,
                "status": order.status,
                "customer": customer.name,
                "customer_email": customer.email,
                "item_count": order.item_count,
                "order_total": str(order_total),
                "items": line_items,
            }
        )

    # One extra query for the global totals.  ``distinct=True`` is required
    # because the implicit JOIN to items would otherwise multiply the order
    # count by the number of items per order.
    totals = Order.objects.aggregate(
        order_count=Count("pk", distinct=True),
        item_count=Count("items"),
        grand_total=Sum(F("items__quantity") * F("items__unit_price")),
    )

    return {
        "orders": order_summaries,
        "totals": {
            "order_count": totals["order_count"] or 0,
            "item_count": totals["item_count"] or 0,
            "grand_total": str(Decimal(totals["grand_total"] or 0).quantize(Decimal("0.01"))),
        },
    }


def count_queries() -> dict[str, int]:
    """Return the number of SQL queries executed so far in this connection."""
    return {"query_count": len(connection.queries)}
