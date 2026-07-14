"""Tenant-aware managers and querysets.

The :class:`TenantManager` automatically applies ``.filter(tenant=<current>)``
to every queryset so application code never has to filter manually.  A
``raw`` accessor is provided for the rare cases where unscoped access is
genuinely required (migrations, admin superuser views) -- this is deliberate
and explicit so it cannot happen by accident.
"""
from __future__ import annotations

from typing import Any

from django.db import models

from tenants.context import get_current_tenant


class TenantQuerySet(models.QuerySet):
    """Queryset that scopes itself to the current tenant.

    When a tenant is active in the contextvar, every query is filtered by it.
    When no tenant is set (``None``) -- e.g. in management commands -- the
    queryset returns all rows so migrations and data scripts still work.
    """

    def _scoped(self) -> "TenantQuerySet":
        tenant = get_current_tenant()
        if tenant is None:
            # Fail closed: with no tenant in the context, return nothing.
            # This prevents cross-tenant leaks when a developer forgets to
            # set the tenant.  Migrations and admin use ``objects_raw`` /
            # ``raw_all()`` for unscoped access.
            return self.none()
        return self.filter(tenant=tenant)

    def get_queryset(self) -> "TenantQuerySet":  # type: ignore[override]
        """Return the tenant-scoped queryset by default."""
        return super().get_queryset()._chain()._scoped()

    # ---- Explicit unscoped access -------------------------------------
    def raw_all(self) -> "TenantQuerySet":
        """Return ALL rows ignoring the current tenant.

        This is intentionally verbose so it cannot be used by accident.
        Use only in migrations, system scripts or superuser admin views.
        """
        return super().get_queryset()._chain()


class TenantManager(models.Manager.from_queryset(TenantQuerySet)):
    """Manager that returns tenant-scoped querysets by default.

    ``Model.objects`` uses this manager, so ``Model.objects.all()`` is
    automatically scoped to the current tenant.  ``Model.objects.raw_all()``
    bypasses the scope explicitly.
    """

    def get_queryset(self) -> "TenantQuerySet":  # type: ignore[override]
        return self._queryset_class(self.model, using=self._db)._scoped()

    def raw_all(self) -> "TenantQuerySet":
        """Return ALL rows ignoring the current tenant (explicit bypass)."""
        return super().get_queryset()._chain()

    def create(self, **kwargs: Any) -> Any:
        """Auto-assign the current tenant if not explicitly provided."""
        tenant = get_current_tenant()
        if tenant is not None and "tenant" not in kwargs and "tenant_id" not in kwargs:
            kwargs["tenant"] = tenant
        return super().create(**kwargs)

    def bulk_create(self, objs: Any, **kwargs: Any) -> Any:
        """Auto-assign the current tenant to objects missing one."""
        tenant = get_current_tenant()
        if tenant is not None:
            for obj in objs:
                if getattr(obj, "tenant_id", None) is None:
                    obj.tenant = tenant
        return super().bulk_create(objs, **kwargs)


class AllObjectsManager(models.Manager):
    """An *unscoped* manager kept as ``objects_raw`` for admin/migrations.

    Having a separate manager (rather than only ``raw_all()``) lets the Django
    admin and migrations use a normal ``.objects``-style API without the
    tenant filter.  It is named ``objects_raw`` to make the bypass obvious.
    """


__all__ = ["TenantQuerySet", "TenantManager", "AllObjectsManager"]
