"""App configuration for the email queue application."""
from __future__ import annotations

from django.apps import AppConfig


class EmailQueueConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "email_queue"
    verbose_name = "Email Queue"
