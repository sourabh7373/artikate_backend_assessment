# DESIGN.md — Architecture & Design Decisions

This document explains the architecture of the Artikate backend assessment and
the reasoning behind each major decision. Diagrams use Mermaid syntax.

---

## 1. System Architecture

```mermaid
flowchart TB
    subgraph Client
        CLI[Client / curl / browser]
    end

    subgraph Django
        MW[Middleware stack]
        MW --> TM[TenantMiddleware]
        MW --> SM[SilkyMiddleware]
        MW --> VIEWS[Views]
        VIEWS --> ORD[orders app]
        VIEWS --> EMAIL[email_queue app]
        VIEWS --> TEN[tenants app]
    end

    subgraph Data
        PG[(PostgreSQL / SQLite)]
        ORD --> PG
        TEN --> PG
        EMAIL --> PG
    end

    subgraph Async
        EMAIL -->|delay| BROKER[(Redis Broker)]
        BROKER --> WORKER[Celery Worker]
        WORKER --> RL[Token Bucket Limiter]
        RL --> REDIS[(Redis)]
        WORKER --> SMTP[Email Backend]
        WORKER -->|DLQ| DLQ[(Dead Letter Queue)]
    end

    CLI --> MW
```

### Layering principles

1. **Views are thin** — they delegate to service functions
   (`orders/services.py`) or Celery tasks (`email_queue/tasks.py`).
2. **Models hold state; services hold behaviour.** This keeps business logic
   testable without an HTTP layer.
3. **Managers enforce invariants** — the `TenantManager` guarantees
   scoping at the ORM layer, not the view layer, so it cannot be bypassed by
   a forgotten `.filter()`.
4. **Cross-cutting concerns live in middleware** — tenant resolution and
   profiling are applied uniformly to every request.

---

## 2. Section 1 — N+1 Query Diagnosis

### Data model

```mermaid
erDiagram
    CUSTOMER ||--o{ ORDER : places
    ORDER ||--o{ ORDERITEM : contains
    PRODUCT ||--o{ ORDERITEM : "ordered in"

    CUSTOMER {
        bigint id PK
        string name
        string email
    }
    ORDER {
        bigint id PK
        bigint customer_id FK
        string status
    }
    ORDERITEM {
        bigint id PK
        bigint order_id FK
        bigint product_id FK
        int quantity
        decimal unit_price
    }
    PRODUCT {
        bigint id PK
        string sku
        string name
        decimal price
    }
```

### Query strategy comparison

```mermaid
flowchart LR
    subgraph Slow["Slow path (N+1)"]
        S1[1 query: orders] --> S2[N queries: customers]
        S2 --> S3[N queries: items]
        S3 --> S4["N×I queries: products"]
    end
    subgraph Fast["Fast path (optimised)"]
        F1["1 query: orders JOIN customer"] --> F2["1 query: items JOIN product"]
        F2 --> F3["1 query: aggregate totals"]
    end
```

**Decision**: Use `select_related` for forward FKs (single JOIN),
`prefetch_related` for reverse FKs (secondary query with nested
`select_related`), and `annotate`/`aggregate` to push computation into SQL.
This reduces the query count from O(N×I) to O(1).

See [`SECTION1/incident_log.md`](SECTION1/incident_log.md) for the full
investigation.

---

## 3. Section 2 — Async Email Queue

### Task lifecycle

```mermaid
stateDiagram-v2
    [*] --> Submitted: POST /api/email/submit/
    Submitted --> Queued: send_email_job.delay()
    Queued --> Sent: send_mail succeeds
    Queued --> Queued: rate limit denied → retry
    Queued --> Queued: send fails → retry (backoff)
    Queued --> DeadLetter: retries exhausted
    Sent --> [*]
    DeadLetter --> [*]
```

### Rate limiter: token bucket

```mermaid
flowchart TD
    REQ[Task requests token] --> LUA[Redis EVALSHA Lua script]
    LUA --> CALC[Compute refill since last ts]
    CALC --> CLAMP[Clamp tokens to capacity]
    CLAMP --> CHECK{tokens >= 1?}
    CHECK -->|yes| DEC[Decrement, return 1]
    CHECK -->|no| DENY[Return 0]
    DEC --> ALLOW[Allow send]
    DENY --> RETRY[Retry task later]
```

**Why a Lua script?** The check-and-decrement must be **atomic**. A
read-modify-write split across multiple Redis commands would race across
workers and allow the limit to be exceeded. `EVALSHA` runs the whole script as
a single atomic command.

**Why token bucket over alternatives?** See
[`SECTION2/README.md`](SECTION2/README.md) for the full comparison. In short:
bounded bursts, O(1) memory, single atomic script.

### Reliability knobs

| Setting | Value | Rationale |
|---------|-------|-----------|
| `acks_late` | `True` | Ack only after task completes → redeliver on crash |
| `task_reject_on_worker_lost` | `True` | Requeue on SIGKILL/OOM |
| `task_acks_on_failure_or_timeout` | `False` | Don't ack failures; let retry/DLQ handle |
| `prefetch_multiplier` | `1` | Fair distribution; no message hoarding |
| `visibility_timeout` | `3600` | Longer than longest task + retries |
| `retry_backoff` | `True` | Exponential: 1, 2, 4, 8, 16s |
| `retry_jitter` | `True` | Avoid thundering herd on SMTP |
| `max_retries` | `5` | Then → dead-letter queue |

### Fail Open vs Fail Closed

When Redis is down the limiter raises `RateLimiterUnavailable`. The task
**fails closed** (`Reject(requeue=True)`) — it does **not** send without a
limit check. This guarantees the 200/min cap is never exceeded, at the cost
of delaying emails until Redis recovers.

---

## 4. Section 3 — Multi-Tenant Isolation

### Context flow

```mermaid
sequenceDiagram
    participant C as Client
    participant MW as TenantMiddleware
    participant CV as ContextVar
    participant MGR as TenantManager
    participant DB as Database

    C->>MW: GET /api/tenants/orders/ (X-Tenant-ID: acme)
    MW->>CV: set_current_tenant(acme)
    MW->>MGR: Order.objects.all()
    MGR->>CV: get_current_tenant() → acme
    MGR->>DB: SELECT ... WHERE tenant_id = acme
    DB-->>MGR: acme orders only
    MGR-->>MW: scoped queryset
    MW->>CV: reset_current_tenant() (finally)
    MW-->>C: 200 OK (acme orders)
```

### Why ContextVar (not threading.local)

```mermaid
flowchart TD
    REQ[Request] --> THREAD{Threading model?}
    THREAD -->|WSGI: 1 thread/req| TL[threading.local: OK]
    THREAD -->|ASGI: many coroutines/1 thread| TLX[threading.local: LEAKS]
    THREAD -->|Greenlets: many/1 thread| TLG[threading.local: LEAKS]
    REQ --> CV[ContextVar]
    CV -->|async-safe| OK1[✅ ASGI]
    CV -->|greenlet-safe| OK2[✅ gevent]
    CV -->|thread-safe| OK3[✅ WSGI]
```

`ContextVar` is the only strategy safe across WSGI, ASGI, and greenlets
because it is keyed by **execution context**, not thread identity.

### Manager design

* `objects` = `TenantManager` (scoped) — the default, used by all app code.
* `objects_raw` = `AllObjectsManager` (unscoped) — for admin/migrations.
* `objects.raw_all()` — explicit method bypass.
* `None` tenant → no filter (migrations, system scripts).

This makes the scoped path the path of least resistance and the bypass
explicit and auditable.

---

## 5. Testing Strategy

```mermaid
flowchart LR
    UNIT[Unit tests] --> S1[Section 1: query counts]
    UNIT --> S2[Section 2: task lifecycle]
    UNIT --> S3[Section 3: isolation]
    S1 --> ASSERT[assert query count]
    S2 --> MOCK[mock limiter/SMTP]
    S2 --> REDIS[Redis integration - skippable]
    S3 --> CTX[tenant_context manager]
    S3 --> HTTP[TestClient + headers]
```

* **Section 1**: `CaptureQueriesContext` asserts the slow path issues >N
  queries and the fast path ≤4.
* **Section 2**: Celery runs in eager mode (`CELERY_TASK_ALWAYS_EAGER=True`)
  so tasks execute synchronously. The rate limiter and SMTP are mocked for
  deterministic tests; Redis integration tests are marked and skipped if
  Redis is absent.
* **Section 3**: The `tenant_context` context manager and Django's test
  client (with `HTTP_X_TENANT_ID`) verify scoping and middleware behaviour.

---

## 6. Configuration & Environment

All runtime configuration is via environment variables (see `.env.example`),
read in `config/settings.py` with sensible defaults. This keeps the project
12-factor compliant and identical across local, Docker, and CI.

| Variable | Default | Purpose |
|----------|---------|---------|
| `DATABASE_URL` | SQLite | Database connection |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis for broker + limiter |
| `CELERY_BROKER_URL` | Redis | Celery broker |
| `EMAIL_RATE_LIMIT_CAPACITY` | `200` | Token bucket capacity |
| `EMAIL_RATE_LIMIT_REFILL_RATE` | `200` | Tokens per window |
| `EMAIL_RATE_LIMIT_REFILL_WINDOW_SECONDS` | `60` | Refill window |
| `SILK_ENABLED` | `true` | django-silk profiler |

---

## 7. Code Quality

* **PEP 8** compliant (enforced via ruff, `line-length=100`).
* **Type hints** on all public functions.
* **Docstrings** on every module, class, and non-trivial function.
* **Logging** via Python `logging` (configured in `settings.LOGGING`).
* **No `TODO` comments**, no placeholder code, no unused imports.
* **Migrations** are committed and reproducible.
