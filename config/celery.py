"""Celery application instance for the Artikate backend assessment.

This module configures the Celery app, wires up the Django settings and
auto-discovers tasks declared inside each installed app's ``tasks`` module.
"""
from __future__ import annotations

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app: Celery = Celery("artikate_backend_assessment")

# Configuration is read from Django settings (prefixed with ``CELERY_``).
app.config_from_object("django.conf:settings", namespace="CELERY")

# Discover ``tasks`` modules for every installed application.
app.autodiscover_tasks()


@app.on_after_configure.connect
def _configure_email_queue(sender: Celery, **_kwargs: object) -> None:
    """Wire the Redis token-bucket rate limiter into the email queue.

    Importing lazily inside the signal handler avoids a circular import
    between :mod:`config.celery` and :mod:`email_queue.rate_limiter`.
    """
    try:
        from email_queue.rate_limiter import configure_celery_rate_limit

        configure_celery_rate_limit(sender)
    except Exception:  # pragma: no cover - defensive: limiter is optional
        import logging

        logging.getLogger(__name__).warning(
            "Email queue rate limiter could not be configured", exc_info=True
        )


@app.task(bind=True)
def debug_task(self) -> str:  # type: ignore[no-untyped-def]
    """Tiny introspection task used by ``celery inspect``."""
    return f"Request: {self.request!r}"
