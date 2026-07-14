"""Models for the tenants application.

* :class:`Tenant` -- the tenant entity (organisation/workspace).
* :class:`Order` -- a tenant-scoped order used to demonstrate isolation.

The :class:`Order` model uses :class:`TenantManager` as its default ``objects``
manager so every queryset is automatically scoped.  An unscoped
``objects_raw`` manager is available for migrations and the admin.
"""
from __future__ import annotations

from django.db import models

from tenants.managers import AllObjectsManager, TenantManager


class Tenant(models.Model):
    """A tenant (organisation) that owns a set of orders."""

    name = models.CharField(max_length=200, unique=True)
    slug = models.SlugField(max_length=200, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.name


class Order(models.Model):
    """A tenant-scoped order.

    ``objects`` is the tenant-aware manager (auto-filters by current tenant).
    ``objects_raw`` is an unscoped manager for migrations/admin.
    """

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="orders",
    )
    reference = models.CharField(max_length=100)
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    # Default manager: tenant-scoped.
    objects = TenantManager()
    # Unscoped manager: explicit bypass for admin/migrations.
    objects_raw = AllObjectsManager()

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "reference"], name="unique_reference_per_tenant"),
        ]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.reference} ({self.tenant.name})"
