"""Tenants application.

Implements multi-tenant data isolation using:

* a :class:`contextvars.ContextVar` to hold the current tenant,
* :class:`TenantMiddleware` to extract the tenant from the ``X-Tenant-ID``
  header (or subdomain) and set the contextvar for the request,
* :class:`TenantManager` / :class:`TenantQuerySet` that automatically apply
  ``.filter(tenant=current_tenant)`` so developers never filter manually.
"""
from __future__ import annotations

from tenants.context import get_current_tenant, set_current_tenant, tenant_context

__all__ = ["get_current_tenant", "set_current_tenant", "tenant_context"]
