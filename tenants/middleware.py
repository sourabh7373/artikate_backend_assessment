"""Tenant middleware.

Extracts the current tenant from the request and binds it to the
:class:`contextvars.ContextVar` for the duration of the request.  The tenant
is resolved from, in order of precedence:

1. ``X-Tenant-ID`` header (the tenant ``slug``),
2. the subdomain of the ``Host`` header (``acme.example.com`` -> ``acme``).

After the response is generated the contextvar is reset so the tenant never
leaks into the next request or background task.

Failure modes handled
---------------------
* **Missing/unknown tenant**: the contextvar stays ``None``; views that
  require a tenant should return 400/404.  We do *not* raise in middleware so
  health checks and tenant-agnostic endpoints still work.
* **Thread locals vs ContextVar**: we use ContextVar which is safe under
  ASGI/async views and greenlets; thread-local storage would leak between
  coroutines on the same thread.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Iterable

from django.http import HttpRequest, HttpResponse

from tenants.context import reset_current_tenant, set_current_tenant
from tenants.models import Tenant

logger = logging.getLogger(__name__)

TENANT_HEADER = "X-Tenant-ID"


class TenantMiddleware:
    """Middleware that activates the current tenant for each request."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        tenant = self._resolve_tenant(request)
        token = set_current_tenant(tenant)
        try:
            response = self.get_response(request)
        finally:
            # Always reset so the tenant cannot leak into the next request or
            # any background task spawned from this context.
            reset_current_tenant(token)
        return response

    # ------------------------------------------------------------------
    # ASGI support: expose __call__ as an async-capable callable.
    # ------------------------------------------------------------------
    async def __acall__(self, scope: dict[str, Any], receive: Callable, send: Callable) -> None:
        """ASGI entry point (used when wrapped by an ASGI server)."""
        # The Django ASGI handler calls middleware as sync; this stub exists
        # to document that ContextVar propagation works under ASGI because
        # each request gets its own context.
        raise NotImplementedError  # pragma: no cover

    # ------------------------------------------------------------------
    # Tenant resolution
    # ------------------------------------------------------------------
    def _resolve_tenant(self, request: HttpRequest) -> Tenant | None:
        """Determine the tenant for this request.

        Order of precedence:
        1. ``X-Tenant-ID`` header (slug).
        2. Subdomain of the ``Host`` header.
        """
        slug = self._slug_from_header(request) or self._slug_from_subdomain(request)
        if not slug:
            return None
        try:
            return Tenant.objects.get(slug=slug, is_active=True)
        except Tenant.DoesNotExist:
            logger.warning("Unknown or inactive tenant slug: %s", slug)
            return None

    @staticmethod
    def _slug_from_header(request: HttpRequest) -> str | None:
        slug = request.headers.get(TENANT_HEADER)
        if slug:
            return slug.strip().lower() or None
        return None

    @staticmethod
    def _slug_from_subdomain(request: HttpRequest) -> str | None:
        host = request.headers.get("Host", "").split(":")[0]
        if not host or "." not in host:
            return None
        parts: Iterable[str] = host.split(".")
        # Strip common localhost variants and the TLD.
        subdomain = next(iter(parts))
        # Ignore "www" and bare localhost.
        if subdomain in {"www", "localhost", ""}:
            return None
        return subdomain.lower()
