"""Celery tasks for the email queue.

The :func:`send_email_job` task is the heart of Section 2.  It:

* looks up the :class:`EmailJob` row by id,
* consults the Redis token-bucket rate limiter before sending,
* sends the email via Django's email backend,
* on failure retries with exponential backoff (``retry_backoff=True``) and
  jitter (``retry_jitter=True``) up to ``max_retries=5``,
* after exhausting retries publishes the job to the dead-letter queue and
  marks the model row as ``dead_letter``.

Reliability knobs (set in ``config/settings.py``):

* ``acks_late=True`` -- the broker only acks *after* the task returns, so a
  worker killed mid-task causes the message to be redelivered.
* ``task_reject_on_worker_lost=True`` -- if the worker process is lost
  (SIGKILL/OOM) the message is rejected and requeued rather than acked.
* ``task_acks_on_failure_or_timeout=False`` -- a task that raises is *not*
  acked by the failure path; the retry mechanism handles redelivery.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from celery import shared_task
from celery.exceptions import Reject
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from email_queue.models import EmailJob
from email_queue.rate_limiter import RateLimiterUnavailable, get_limiter

logger = logging.getLogger(__name__)

MAX_RETRIES = 5
DLQ_QUEUE = getattr(settings, "CELERY_EMAIL_DLQ_QUEUE", "email_dead_letter")


@shared_task(
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=MAX_RETRIES,
    retry_backoff=True,  # exponential backoff: 1, 2, 4, 8, 16 seconds...
    retry_jitter=True,  # add randomness to avoid thundering herd
    retry_backoff_max=60,
    task_acks_on_failure_or_timeout=False,
)
def send_email_job(self, job_id: int) -> dict[str, Any]:
    """Send a single :class:`EmailJob`.

    Args:
        job_id: Primary key of the :class:`EmailJob` to send.

    Returns:
        A small dict describing the outcome (used by tests and Flower).
    """
    job = EmailJob.objects.get(pk=job_id)

    # ---- Rate limiting -------------------------------------------------
    # The token bucket must be consulted *before* we attempt to send.  If we
    # sent first and then checked the limiter we would blow past the 200/min
    # cap whenever the bucket was empty, which defeats the purpose of the
    # limiter.  Two outcomes are handled here:
    #
    # * ``acquire()`` returns ``False`` -> the bucket is empty; retry the job
    #   later (Celery applies the exponential backoff configured above).
    # * ``acquire()`` raises ``RateLimiterUnavailable`` -> Redis is down.  We
    #   fail closed by rejecting the message with ``requeue=True`` so it is
    #   redelivered rather than dropped or sent without a limit check.
    limiter = get_limiter()
    try:
        allowed = limiter.acquire()
    except RateLimiterUnavailable:
        # Redis unavailable: fail closed so the job is requeued, not lost.
        raise Reject(requeue=True)

    if not allowed:
        # Bucket empty: back off and let Celery retry with backoff/jitter.
        raise self.retry()

    # ---- Send ----------------------------------------------------------
    try:
        send_mail(
            subject=job.subject,
            message=job.body,
            from_email=job.from_email,
            recipient_list=[job.to_email],
            fail_silently=False,
        )
    except Exception as exc:  # noqa: BLE001 - we retry on any send error
        logger.warning("Email send failed for job %s: %s", job_id, exc)
        _handle_failure(self, job, exc)
        # If the model says we've exhausted retries, the DLQ publish has
        # already happened in _handle_failure.  Re-raise the original error
        # so the task is marked failed (not retried again).
        if job.attempt_count >= MAX_RETRIES:
            raise
        raise self.retry(exc=exc)

    job.mark_sent()
    logger.info("Email job %s sent to %s", job_id, job.to_email)
    return {"job_id": job_id, "status": "sent"}


def _handle_failure(task: Any, job: EmailJob, exc: Exception) -> None:
    """Update the job row and route to the DLQ when retries are exhausted.

    The decision to dead-letter is based on the model's ``attempt_count``
    (incremented by :meth:`EmailJob.mark_retry`) rather than Celery's
    ``request.retries`` so it is deterministic and testable in eager mode.
    """
    next_count = job.attempt_count + 1

    if next_count > MAX_RETRIES:
        # Exhausted retries -> dead-letter queue.
        _publish_to_dlq(job, exc)
        job.mark_dead_letter(str(exc))
        logger.error("Job %s moved to dead-letter queue: %s", job.pk, exc)
        return

    # Compute the next attempt time for observability (Celery computes the
    # actual backoff delay; we just mirror it on the model).
    backoff = min(2 ** (next_count - 1), 60)
    next_at = timezone.now() + timedelta(seconds=backoff)
    job.mark_retry(str(exc), next_at)


def _publish_to_dlq(job: EmailJob, exc: Exception) -> None:
    """Publish the failed job payload to the dead-letter queue.

    We use a dedicated Celery queue (``email_dead_letter``) so operators can
    inspect/replay failed jobs without them mixing with live traffic.
    """
    from config.celery import app as celery_app

    payload = {
        "job_id": job.pk,
        "to_email": job.to_email,
        "subject": job.subject,
        "last_error": str(exc),
        "attempt_count": job.attempt_count,
    }
    celery_app.send_task(
        "email_queue.dead_letter_record",
        kwargs=payload,
        queue=DLQ_QUEUE,
    )


@shared_task(name="email_queue.dead_letter_record", queue=DLQ_QUEUE)
def dead_letter_record(
    job_id: int,
    to_email: str,
    subject: str,
    last_error: str,
    attempt_count: int,
) -> dict[str, Any]:
    """Record a dead-letter entry (separate queue for inspection/replay).

    This task runs on the DLQ queue so it doesn't compete with live sends.
    """
    logger.error(
        "DEAD LETTER: job=%s to=%s subject=%r attempts=%s error=%s",
        job_id,
        to_email,
        subject,
        attempt_count,
        last_error,
    )
    return {
        "job_id": job_id,
        "to_email": to_email,
        "subject": subject,
        "last_error": last_error,
        "attempt_count": attempt_count,
    }


class RateLimitExceeded(Exception):
    """Raised internally when the token bucket denies a request."""
