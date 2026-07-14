"""Tests for Section 1: the N+1 query problem and its optimisation.

These tests prove:

* the slow implementation issues far more queries than the fast one,
* the fast implementation uses a small, constant number of queries,
* both implementations return equivalent data.
"""
from __future__ import annotations

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from orders.services import build_summary_fast, build_summary_slow


pytestmark = pytest.mark.django_db


def test_slow_summary_produces_n_plus_1_queries(orders_data) -> None:
    """The slow path should issue many more queries than orders exist."""
    with CaptureQueriesContext(connection) as ctx:
        build_summary_slow()
    slow_count = len(ctx.captured_queries)
    # 20 orders * (1 customer + 1 items + 3 products) + 1 base = ~101 queries.
    assert slow_count > orders_data["order_count"], (
        f"Expected N+1 (> {orders_data['order_count']} queries), got {slow_count}"
    )


def test_fast_summary_uses_constant_queries(orders_data) -> None:
    """The fast path should use a small, bounded number of queries."""
    with CaptureQueriesContext(connection) as ctx:
        build_summary_fast()
    fast_count = len(ctx.captured_queries)
    # 1 (orders+customer JOIN) + 1 (items+product prefetch) + 1 (aggregate) = 3.
    assert fast_count <= 4, f"Expected <=4 queries, got {fast_count}"


def test_fast_uses_fewer_queries_than_slow(orders_data) -> None:
    """The optimised path must issue dramatically fewer queries."""
    # NOTE: do not call reset_queries() between contexts — it clears the
    # shared queries_log and would wipe the first context's captured list.
    with CaptureQueriesContext(connection) as slow_ctx:
        build_summary_slow()
    with CaptureQueriesContext(connection) as fast_ctx:
        build_summary_fast()
    assert len(fast_ctx.captured_queries) < len(slow_ctx.captured_queries)


def test_slow_and_fast_return_equivalent_data(orders_data) -> None:
    """Both implementations must return the same totals and order count."""
    slow = build_summary_slow()
    fast = build_summary_fast()
    assert slow["totals"]["order_count"] == fast["totals"]["order_count"]
    assert slow["totals"]["item_count"] == fast["totals"]["item_count"]
    assert slow["totals"]["grand_total"] == fast["totals"]["grand_total"]
    # Same number of per-order summaries.
    assert len(slow["orders"]) == len(fast["orders"])


def test_fast_summary_grand_total_is_correct(orders_data) -> None:
    """The grand total should equal 20 orders * 3 items * 2 qty * 10.00."""
    fast = build_summary_fast()
    # 20 orders * 3 items * 2 qty * 10.00 = 1200.00
    assert fast["totals"]["grand_total"] == "1200.00"
    assert fast["totals"]["item_count"] == 60
    assert fast["totals"]["order_count"] == 20


def test_fast_summary_annotates_item_count(orders_data) -> None:
    """Each order summary should carry the annotated item count."""
    fast = build_summary_fast()
    for order in fast["orders"]:
        assert order["item_count"] == 3


def test_slow_endpoint_returns_200(client, orders_data) -> None:
    """The slow HTTP endpoint should respond 200."""
    response = client.get("/api/orders/summary/")
    assert response.status_code == 200
    body = response.json()
    assert body["implementation"] == "slow"
    assert body["summary"]["totals"]["order_count"] == 20


def test_fast_endpoint_returns_200(client, orders_data) -> None:
    """The optimised HTTP endpoint should respond 200."""
    response = client.get("/api/orders/summary/optimized/")
    assert response.status_code == 200
    body = response.json()
    assert body["implementation"] == "optimized"
    assert body["summary"]["totals"]["order_count"] == 20


def test_empty_dataset_returns_zero_totals(django_db_setup) -> None:
    """With no orders both paths should return zero totals without error."""
    slow = build_summary_slow()
    fast = build_summary_fast()
    assert slow["totals"]["order_count"] == 0
    assert fast["totals"]["order_count"] == 0
    assert fast["totals"]["grand_total"] == "0.00"
