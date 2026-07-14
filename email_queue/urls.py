"""URL routes for the email queue application."""
from __future__ import annotations

from django.urls import path

from email_queue import views

app_name = "email_queue"

urlpatterns = [
    path("submit/", views.submit_email, name="submit"),
    path("status/<int:job_id>/", views.job_status, name="status"),
    path("stats/", views.job_stats, name="stats"),
    path("healthz/", views.healthz, name="healthz"),
]
