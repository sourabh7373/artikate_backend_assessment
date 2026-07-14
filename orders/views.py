"""Views for the orders application.

Two endpoints expose the same business operation so the reviewer can compare
the broken and optimised implementations side by side in django-silk:

* ``GET /api/orders/``                  -- index of available Orders endpoints.
* ``GET /api/orders/summary/``          -- the slow (N+1) version.
* ``GET /api/orders/summary/optimized/`` -- the fast version.

Both summary endpoints return JSON with the same shape.
"""
from __future__ import annotations

import logging
import time

from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET

from orders.services import build_summary_fast, build_summary_slow

logger = logging.getLogger(__name__)


@require_GET
def order_index(request) -> JsonResponse:
    """Return a JSON listing of the available Orders API endpoints."""
    endpoints = [
        {
            "path": reverse("orders:summary-slow"),
            "method": "GET",
            "description": "Order summary (slow, N+1 implementation).",
        },
        {
            "path": reverse("orders:summary-fast"),
            "method": "GET",
            "description": "Order summary (optimised implementation).",
        },
    ]
    return JsonResponse({"endpoints": endpoints})


@require_GET
def order_summary_slow(request) -> JsonResponse:
    """Return the order summary using the N+1 (broken) implementation."""
    start = time.perf_counter()
    summary = build_summary_slow()
    elapsed_ms = (time.perf_counter() - start) * 1000
    logger.info("order_summary_slow completed in %.2f ms", elapsed_ms)
    return JsonResponse(
        {
            "implementation": "slow",
            "elapsed_ms": round(elapsed_ms, 2),
            "summary": summary,
        }
    )


@require_GET
def order_summary_fast(request) -> JsonResponse:
    """Return the order summary using the optimised implementation."""
    start = time.perf_counter()
    summary = build_summary_fast()
    elapsed_ms = (time.perf_counter() - start) * 1000
    logger.info("order_summary_fast completed in %.2f ms", elapsed_ms)
    return JsonResponse(
        {
            "implementation": "optimized",
            "elapsed_ms": round(elapsed_ms, 2),
            "summary": summary,
        }
    )
