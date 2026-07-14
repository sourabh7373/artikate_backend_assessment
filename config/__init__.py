"""Project configuration package for the Artikate backend assessment.

Importing :mod:`config.celery` here ensures the Celery app is created before
Django apps load, so ``@shared_task`` decorators resolve to the same app.
"""
from __future__ import annotations

from .celery import app as celery_app

__all__ = ["celery_app"]
