"""URL routes for the orders application."""
from __future__ import annotations

from django.urls import path

from orders import views

app_name = "orders"

urlpatterns = [
    # Index of available Orders API endpoints.
    path("", views.order_index, name="index"),
    # The intentionally slow (N+1) endpoint.
    path("summary/", views.order_summary_slow, name="summary-slow"),
    # The optimised endpoint.
    path("summary/optimized/", views.order_summary_fast, name="summary-fast"),
]
