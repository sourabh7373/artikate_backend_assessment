"""Admin configuration for the orders application.

The admin uses ``list_select_related``, ``raw_id_fields`` and
``autocomplete_fields`` to avoid N+1 queries on the changelist pages -- the
same optimisation principles demonstrated in :mod:`orders.services`.
"""
from __future__ import annotations

from django.contrib import admin

from orders.models import Customer, Order, OrderItem, Product


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("name", "email", "phone", "created_at")
    search_fields = ("name", "email")


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("sku", "name", "price", "created_at")
    search_fields = ("sku", "name")
    list_editable = ("price",)


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 1
    # raw_id_fields avoids loading every product in a <select> dropdown.
    raw_id_fields = ("product",)
    # autocomplete_fields requires the target admin to define search_fields.
    autocomplete_fields = ("product",)


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "customer", "status", "placed_at", "item_count")
    list_filter = ("status", "placed_at")
    search_fields = ("customer__name", "customer__email")
    # JOIN the customer on the changelist to avoid N+1.
    list_select_related = ("customer",)
    raw_id_fields = ("customer",)
    autocomplete_fields = ("customer",)
    inlines = [OrderItemInline]

    @admin.display(description="Items")
    def item_count(self, obj: Order) -> int:
        return obj.items.count()
