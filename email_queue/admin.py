"""Admin configuration for the email queue application."""
from __future__ import annotations

from django.contrib import admin

from email_queue.models import EmailJob


@admin.register(EmailJob)
class EmailJobAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "to_email",
        "subject",
        "status",
        "attempt_count",
        "created_at",
        "next_attempt_at",
    )
    list_filter = ("status", "created_at")
    search_fields = ("to_email", "subject", "celery_task_id")
    readonly_fields = (
        "created_at",
        "updated_at",
        "celery_task_id",
        "attempt_count",
        "next_attempt_at",
    )
    ordering = ("-created_at",)
