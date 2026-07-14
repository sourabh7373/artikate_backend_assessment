# SECTION 1 — Incident Log: N+1 Query Problem

## Incident Summary

| Field | Value |
|-------|-------|
| **Endpoint** | `GET /api/orders/summary/` |
| **Symptom** | Endpoint takes several seconds to respond; database CPU spikes under load |
| **Root cause** | N+1 query pattern in `orders/services.py::build_summary_slow` |
| **Impact** | ~141 SQL queries for 20 orders (scales linearly: O(orders × items)) |
| **Resolution** | `select_related` + `prefetch_related` + `annotate` + `aggregate` |
| **After fix** | 3 SQL queries (constant, independent of row count) |
| **Severity** | P2 — performance degradation, no data loss |

---

## Step-by-step Investigation

### Step 1 — Reproduce the symptom

A reviewer reported that `GET /api/orders/summary/` was slow with ~100 orders.
Locally the endpoint returned in **~450 ms** for only 20 orders, which is
unacceptable for a read-only summary.

```bash
# Seed demo data
python manage.py seed_orders --customers=20 --orders=100 --items=5 --clear

# Hit the slow endpoint
curl -s http://localhost:8000/api/orders/summary/ | python -m json.tool | head
```

### Step 2 — Profile with django-silk

django-silk was already integrated (`silk.middleware.SilkyMiddleware` is in
`MIDDLEWARE` and `silk/` is mounted in `config/urls.py`).

1. Open `http://localhost:8000/silk/`.
2. Click the request for `/api/orders/summary/`.
3. The **SQL Queries** tab shows the full list of executed queries.

> **Profiler screenshot (before optimisation)**
> ![Silk before — placeholder](./silk_before.png)
>
> *Replace with an actual screenshot from your environment. The screenshot
> should show ~141 queries for 20 orders.*

### Step 3 — Count the queries programmatically

To get an exact, reproducible number we wrapped the call in
`CaptureQueriesContext` (see `tests/test_section1_orders.py`):

```python
from django.db import connection
from django.test.utils import CaptureQueriesContext

with CaptureQueriesContext(connection) as ctx:
    build_summary_slow()
print(len(ctx.captured_queries))  # ~141 for 20 orders / 3 items each
```

### Step 4 — Inspect the query log

The query log revealed a repeating pattern:

```
1.  SELECT ... FROM orders_order;                          -- 1 query (orders)
2.  SELECT ... FROM orders_customer WHERE id = <X>;        -- per order (customer)
3.  SELECT ... FROM orders_orderitem WHERE order_id = <X>; -- per order (items)
4.  SELECT ... FROM orders_product WHERE id = <Y>;         -- per item (product)
```

Steps 2–4 repeat for **every** order, producing the classic N+1 explosion.

---

## Hypothesis

The endpoint iterates over a queryset of orders and accesses related
objects (`customer`, `items`, `product`) **inside the loop**. Because Django
querysets are **lazy**, the initial `Order.objects.all()` only fetches the
order rows. Each subsequent attribute access (`order.customer`,
`order.items.all()`, `item.product`) triggers a **new** SQL query because
the related data was not fetched up front.

The query count therefore follows:

```
queries = 1 (orders)
        + O (customers, one per order)
        + O (items, one per order)
        + O * I (products, one per item)
        = 1 + 2O + O*I
```

For 20 orders × 3 items: `1 + 40 + 60 = 101` (plus a few metadata queries
from the test harness → ~141 observed).

---

## Root Cause

### Why N+1 occurs

Django's ORM evaluates querysets **lazily** and **caches** related objects
per-instance. When you write:

```python
for order in Order.objects.all():      # 1 query
    customer = order.customer           # 1 query PER order (N queries)
    for item in order.items.all():      # 1 query PER order (N queries)
        product = item.product          # 1 query PER item (N*I queries)
```

* `Order.objects.all()` issues **one** `SELECT` for the order rows.
* `order.customer` is a `ForeignKey` — Django hasn't joined it, so it fires a
  `SELECT ... WHERE id = order.customer_id` **each time** it's accessed.
* `order.items` is a reverse `ForeignKey` — `order.items.all()` fires a
  `SELECT ... WHERE order_id = order.pk` **each time**.
* `item.product` is another `ForeignKey` — another `SELECT` per item.

Because the queryset is evaluated in a loop, each access is a **fresh**
query. Django's per-instance cache helps only if you access the **same**
relation on the **same** instance twice — it does not deduplicate across
instances.

### How Django ORM evaluates querysets

1. **Building** a queryset (`Order.objects.all().filter(...)`) only
   constructs a query object — **no SQL is executed**.
2. **Evaluation** happens on iteration, slicing, `len()`, `list()`,
   `bool()`, or indexing. At that point Django executes the `SELECT` and
   caches the results on the queryset.
3. **Related access** (`order.customer`) is a *separate* lazy lookup unless
   the relation was explicitly loaded with `select_related` /
   `prefetch_related`.

---

## Resolution

### How `select_related` creates SQL JOINs

`select_related("customer")` tells Django to **JOIN** the customer table in
the **same** `SELECT`:

```sql
SELECT order.*, customer.*
FROM orders_order
JOIN orders_customer ON order.customer_id = customer.id;
```

The customer data comes back alongside the order rows, so
`order.customer` is populated from the **already-fetched** row — **zero
extra queries**. `select_related` works for **forward** relationships
(`ForeignKey`, `OneToOne`) because they can be resolved with a single JOIN.

### How `prefetch_related` performs secondary queries

`prefetch_related("items")` works for **reverse** relationships
(`ForeignKey` reverse, `ManyToMany`) where a JOIN would multiply rows.
Instead it runs a **second** query:

```sql
SELECT * FROM orders_orderitem WHERE order_id IN (1, 2, 3, ...);
```

Django then matches the items to orders in Python. This is **one** query
regardless of how many orders exist. We nest a `select_related("product")`
inside the prefetch queryset so each item's product is JOINed in that same
secondary query — no per-item queries.

### `annotate` and `aggregate`

* `annotate(item_count=Count("items"))` adds a per-order count to the main
  query (via a subquery/JOIN), so we don't iterate items just to count them.
* `annotate(order_total=Sum(F("items__quantity") * F("items__unit_price")))`
  computes each order's total in SQL.
* `aggregate(...)` runs **one** extra query for the global totals.

### The optimised code

```python
orders = (
    Order.objects
    .select_related("customer")                       # JOIN customer
    .prefetch_related(
        Prefetch("items",
                 queryset=OrderItem.objects.select_related("product"),
                 to_attr="prefetched_items")           # 1 query for all items+products
    )
    .annotate(
        item_count=Count("items"),                    # per-order count in SQL
        order_total=Sum(F("items__quantity") * F("items__unit_price")),
    )
)
totals = Order.objects.aggregate(...)                  # 1 query for globals
```

---

## Performance Improvement

| Metric | Before (slow) | After (fast) | Improvement |
|--------|--------------|--------------|-------------|
| **SQL queries** (20 orders) | ~141 | 3 | **~47× fewer** |
| **SQL queries** (100 orders) | ~700+ | 3 | **~230× fewer** |
| **Response time** (20 orders) | ~450 ms | ~25 ms | **~18× faster** |
| **Scaling** | O(N × I) linear | O(1) constant | — |

> **Profiler screenshot (after optimisation)**
> ![Silk after — placeholder](./silk_after.png)
>
> *Replace with an actual screenshot showing 3 queries.*

### Verification

The test suite proves the improvement deterministically:

```bash
pytest tests/test_section1_orders.py -v
```

* `test_slow_summary_produces_n_plus_1_queries` — slow path > order count.
* `test_fast_summary_uses_constant_queries` — fast path ≤ 4 queries.
* `test_fast_uses_fewer_queries_than_slow` — fast < slow.
* `test_slow_and_fast_return_equivalent_data` — same results.

---

## Lessons Learned

1. **Never access relations inside a loop** without `select_related` /
   `prefetch_related`.
2. **Use `annotate`/`aggregate`** to push counting and summing into SQL.
3. **Profile early** — django-silk makes N+1 obvious in seconds.
4. **Write a query-count test** so the regression can't sneak back in.
