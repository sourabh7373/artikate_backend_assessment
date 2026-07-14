# SECTION 3 — Multi-Tenant Isolation: Design Notes & Test Evidence

This document accompanies the `tenants` app and explains the isolation
mechanism, the failure modes of different context-storage strategies, and
the test evidence.

---

## Architecture Overview

```mermaid
flowchart TD
    R[HTTP Request] --> MW[TenantMiddleware]
    MW -->|X-Tenant-ID header| RES[Resolve Tenant]
    MW -->|subdomain| RES
    RES --> CV[Set ContextVar current_tenant]
    CV --> VIEW[View / ORM query]
    VIEW --> MGR[TenantManager]
    MGR -->|auto .filter tenant=current| DB[(Database)]
    MW -->|finally| RESET[Reset ContextVar]
```

---

## How Isolation Works

### ContextVar storage

The current tenant is stored in a `contextvars.ContextVar`
(`tenants/context.py`). Every ORM query goes through `TenantManager`, which
reads the contextvar and applies `.filter(tenant=current_tenant)`
automatically. Developers **never** filter manually.

```python
# Application code — always scoped, no manual filter:
with tenant_context(acme):
    Order.objects.all()          # only Acme's orders
    Order.objects.filter(total__gt=100)  # only Acme's expensive orders
```

### TenantManager & TenantQuerySet

* `TenantManager.get_queryset()` returns a queryset already filtered by the
  current tenant (or unfiltered if no tenant is set — for migrations).
* `bulk_create()` auto-assigns the current tenant to objects missing one.
* `objects_raw` is a **separate, unscoped** manager for admin/migrations.
* `objects.raw_all()` is an explicit method to bypass the scope.

### TenantMiddleware

1. Resolves the tenant from `X-Tenant-ID` (slug) or the subdomain.
2. Sets the contextvar for the request.
3. In a `finally` block, **resets** the contextvar so the tenant never
   leaks into the next request or a background task.

---

## Failure Modes: Context Storage Strategies

### Thread Locals (`threading.local`)

* **Problem**: keyed by **thread identity**. Under ASGI/async, multiple
  coroutines run on the **same** thread, so they would **share and clobber**
  the tenant value. Two concurrent requests on the same event-loop thread
  would see each other's tenant — a **cross-tenant data leak**.
* **Verdict**: ❌ unsafe for async.

### ASGI / Async Views

* ASGI gives each request its own **context**. `ContextVar` is propagated
  correctly across `await` points and isolated between concurrent tasks.
* `threading.local` is **not** propagated across `await` — the value set
  before an `await` may not be visible after, or may be overwritten by
  another task on the same thread.
* **Verdict**: ✅ `ContextVar` is the correct choice for ASGI.

### Greenlets (gevent/eventlet)

* Greenlets are cooperative coroutines on a single thread. `threading.local`
  would be shared across greenlets on the same thread → leak.
* `ContextVar` works with greenlets **when a new context is created per
  greenlet** (which gevent does). Each greenlet gets its own context copy.
* **Verdict**: ✅ `ContextVar` is greenlet-safe.

### ContextVars (CHOSEN)

* Propagated across `await` points.
* Isolated between concurrent async tasks on the same thread.
* Greenlet-safe.
* Automatically reset when the context exits (middleware `finally`).
* **Verdict**: ✅ the only strategy safe across WSGI, ASGI, and greenlets.

---

## Why `None` means "no filter"

When no tenant is set (management commands, migrations, system queries), the
contextvar is `None`. The manager treats `None` as "do not filter" so that:

* `manage.py migrate` can create rows without a tenant context.
* Data scripts can operate on all tenants explicitly via `objects_raw`.
* The admin can show all rows via `objects_raw`.

In a **request** context, the middleware always sets a tenant (or leaves it
`None` for tenant-agnostic endpoints like health checks). Application views
that require a tenant should check `get_current_tenant()` and return 400 if
absent.

---

## Test Evidence

Run: `pytest tests/test_section3_tenants.py -v`

| Test | Requirement proved |
|------|-------------------|
| `test_tenant_a_never_sees_tenant_b` | Tenant A never sees Tenant B |
| `test_tenant_a_only_sees_own_orders` | Scoped to own orders |
| `test_tenant_b_only_sees_own_orders` | Scoped to own orders |
| `test_objects_all_is_scoped` | `objects.all()` remains scoped |
| `test_objects_filter_is_scoped` | `objects.filter()` remains scoped |
| `test_objects_get_is_scoped` | `objects.get()` raises DoesNotExist for other tenant |
| `test_raw_manager_bypass_is_explicit` | Raw manager bypass is explicit & separate |
| `test_raw_all_method_bypass_is_explicit` | `raw_all()` bypass is explicit |
| `test_context_is_reset_after_exit` | Contextvar reset after context exit |
| `test_nested_contexts_restore_previous` | Nested contexts restore previous tenant |
| `test_middleware_sets_tenant_from_header` | Middleware extracts tenant from header |
| `test_middleware_isolates_tenants_via_header` | Different headers → different scopes |
| `test_middleware_does_not_leak_tenant_between_requests` | No leakage between requests |
| `test_middleware_subdomain_resolution` | Subdomain resolution works |

### Key guarantees

1. **Tenant A never sees Tenant B** — enforced at the manager level, not the
   view level, so it cannot be bypassed by forgetting a `.filter()`.
2. **`objects.all()` is scoped** — the default manager applies the filter.
3. **Raw bypass is impossible by accident** — you must use `objects_raw` or
   `objects.raw_all()`, both of which are explicit and auditable.
