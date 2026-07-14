"""Management command to seed demo orders for the N+1 demonstration.

Usage::

    python manage.py seed_orders --customers=20 --orders=100 --items=5

This creates enough data to make the N+1 problem obvious in django-silk
(hundreds of queries on the slow endpoint).
"""
from __future__ import annotations

import random
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction

from orders.models import Customer, Order, OrderItem, Product

PRODUCT_NAMES = [
    "Widget", "Gadget", "Sprocket", "Flange", "Cog", "Lever",
    "Pulley", "Bearing", "Spring", "Bolt", "Nut", "Washer",
    "Bracket", "Hinge", "Latch", "Knob", "Handle", "Panel",
    "Module", "Sensor", "Actuator", "Valve", "Gasket", "Seal",
]


class Command(BaseCommand):
    help = "Seed demo customers, products and orders for the N+1 demonstration."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--customers", type=int, default=20, help="Number of customers.")
        parser.add_argument("--orders", type=int, default=100, help="Number of orders.")
        parser.add_argument("--items", type=int, default=5, help="Items per order (approx).")
        parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducibility.")
        parser.add_argument(
            "--clear", action="store_true", help="Delete existing data before seeding."
        )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        rng = random.Random(options["seed"])
        if options["clear"]:
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            Product.objects.all().delete()
            Customer.objects.all().delete()
            self.stdout.write(self.style.WARNING("Cleared existing data."))

        customers = self._create_customers(options["customers"], rng)
        products = self._create_products(rng)
        self._create_orders(customers, products, options["orders"], options["items"], rng)

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {options['customers']} customers, {len(products)} products, "
                f"{options['orders']} orders."
            )
        )

    def _create_customers(self, count: int, rng: random.Random) -> list[Customer]:
        customers: list[Customer] = []
        for i in range(count):
            customers.append(
                Customer(
                    name=f"Customer {i + 1}",
                    email=f"customer{i + 1}@example.com",
                    phone=f"+1-555-{1000 + i}",
                )
            )
        return Customer.objects.bulk_create(customers)

    def _create_products(self, rng: random.Random) -> list[Product]:
        products: list[Product] = []
        for i, name in enumerate(PRODUCT_NAMES):
            products.append(
                Product(
                    sku=f"SKU-{i + 1:03d}",
                    name=name,
                    price=Decimal(rng.randint(100, 9999)) / Decimal("100"),
                )
            )
        return Product.objects.bulk_create(products)

    def _create_orders(
        self,
        customers: list[Customer],
        products: list[Product],
        order_count: int,
        items_per_order: int,
        rng: random.Random,
    ) -> None:
        orders: list[Order] = []
        for i in range(order_count):
            customer = rng.choice(customers)
            orders.append(
                Order(
                    customer=customer,
                    status=rng.choice([Order.Status.PENDING, Order.Status.PAID, Order.Status.SHIPPED]),
                )
            )
        created_orders = Order.objects.bulk_create(orders)

        items: list[OrderItem] = []
        for order in created_orders:
            n_items = rng.randint(1, max(2, items_per_order))
            chosen = rng.sample(products, k=min(n_items, len(products)))
            for product in chosen:
                items.append(
                    OrderItem(
                        order=order,
                        product=product,
                        quantity=rng.randint(1, 5),
                        unit_price=product.price,
                    )
                )
        OrderItem.objects.bulk_create(items)
