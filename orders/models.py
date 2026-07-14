"""Models for the orders application.

The schema is intentionally simple but rich enough to demonstrate the N+1
query problem:

* ``Customer`` 1 -- N ``Order``
* ``Order``   1 -- N ``OrderItem``
* ``Product`` 1 -- N ``OrderItem``

Accessing ``order.customer``, ``order.items`` and ``item.product`` inside a
loop without optimisation triggers a separate query per access.
"""
from __future__ import annotations

from django.db import models

from orders.managers import OrderManager


class TimestampedModel(models.Model):
    """Abstract base providing ``created_at`` / ``updated_at`` columns."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ["-created_at"]


class Customer(TimestampedModel):
    """A person or organisation that places orders."""

    name = models.CharField(max_length=200)
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=30, blank=True)

    class Meta(TimestampedModel.Meta):
        ordering = ["name"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.name


class Product(TimestampedModel):
    """A sellable item with a unit price."""

    sku = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=200)
    price = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta(TimestampedModel.Meta):
        ordering = ["name"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.sku} - {self.name}"


class Order(TimestampedModel):
    """An order placed by a customer, containing one or more line items."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PAID = "paid", "Paid"
        SHIPPED = "shipped", "Shipped"
        CANCELLED = "cancelled", "Cancelled"

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="orders",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    placed_at = models.DateTimeField(auto_now_add=True)

    # Custom manager exposing optimised queryset helpers.
    objects = OrderManager()

    class Meta(TimestampedModel.Meta):
        ordering = ["-placed_at"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"Order #{self.pk} ({self.customer.name})"


class OrderItem(TimestampedModel):
    """A single line item belonging to an order."""

    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name="items",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="order_items",
    )
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta(TimestampedModel.Meta):
        ordering = ["id"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.quantity} x {self.product.name}"
