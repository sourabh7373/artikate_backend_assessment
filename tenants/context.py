"""Tenant context storage using :class:`contextvars.ContextVar`.

Why ContextVar (not ``threading.local``)?
---------------------------------------
* **Async-safe**: a ``ContextVar`` is propagated correctly across ``await``
  points and isolated between concurrent async tasks running on the same
  thread.  ``threading.local`` is *not* -- it is keyed by thread identity, so
  two coroutines on the same event-loop thread would share (and clobber) the
  value.
* **Greenlet-safe**: ``ContextVar`` works with gevent/eventlet because each
  greenlet gets its own context copy when one is explicitly created.
* **ASGI-safe**: each ASGI request runs in its own context, so the tenant set
  by middleware does not leak into the next request.

The middleware sets the contextvar on request entry and the context is
automatically reset when the request's context exits (ASGI) or via the
``finally`` block (WSGI).  We also expose a :func:`tenant_context` context
manager for use in management commands and tests.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import TYPE_CHECKING, Iterator, Optional

if TYPE_CHECKING:
    from tenants.models import Tenant

# ``default=None`` means "no tenant set" (e.g. management commands, system
# queries).  The manager treats ``None`` as "do not filter" so that
# migrations and the admin can still see all rows.
_current_tenant: ContextVar[Optional["Tenant"]] = ContextVar(
    "current_tenant", default=None
)


def get_current_tenant() -> Optional["Tenant"]:
    """Return the tenant bound to the current context, or ``None``."""
    return _current_tenant.get()


def set_current_tenant(tenant: Optional["Tenant"]) -> Token:
    """Bind a tenant to the current context.

    Returns a :class:`contextvars.Token` that should be passed to
    :func:`reset_current_tenant` to restore the previous value.
    """
    return _current_tenant.set(tenant)


def reset_current_tenant(token: Token) -> None:
    """Restore the previous tenant value using the token from ``set``."""
    _current_tenant.reset(token)


@contextmanager
def tenant_context(tenant: Optional["Tenant"]) -> Iterator[None]:
    """Context manager that activates a tenant for its duration.

    Example::

        with tenant_context(tenant_a):
            Order.objects.all()  # only tenant_a's orders
    """
    token = set_current_tenant(tenant)
    try:
        yield
    finally:
        reset_current_tenant(token)
