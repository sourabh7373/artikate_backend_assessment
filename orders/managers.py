"""Custom managers and querysets for the orders application.

The manager/queryset live in a separate module to keep :mod:`orders.models`
focused on field definitions and to avoid circular imports.
"""
from __future__ import annotations

from django.db import models


class OrderQuerySet(models.QuerySet):
    """Custom queryset with reusable optimised lookups."""

    def with_customer(self) -> "OrderQuerySet":
        """JOIN the customer table (forward FK) via ``select_related``."""
        return self.select_related("customer")

    def with_items_and_products(self) -> "OrderQuerySet":
        """Prefetch all items and JOIN each item's product in one query.

        Uses a nested ``Prefetch`` so the per-item ``product`` is loaded with a
        ``select_related`` inside the secondary prefetch query.
        """
        from orders.models import OrderItem

        items_qs = OrderItem.objects.select_related("product")
        return self.prefetch_related(
            models.Prefetch("items", queryset=items_qs, to_attr="prefetched_items")
        )

    def with_aggregates(self) -> "OrderQuerySet":
        """Annotate each order with ``item_count`` and ``order_total``."""
        from django.db.models import Count, F, Sum

        return self.annotate(
            item_count=Count("items"),
            order_total=Sum(F("items__quantity") * F("items__unit_price")),
        )


class OrderManager(models.Manager.from_queryset(OrderQuerySet)):
    """Manager exposing :class:`OrderQuerySet` methods on ``Order.objects``."""


__all__ = ["OrderQuerySet", "OrderManager"]
