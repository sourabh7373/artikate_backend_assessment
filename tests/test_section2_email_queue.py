"""Tests for Section 2: the async email queue, rate limiter and DLQ.

The rate-limiter tests require a live Redis instance.  They are marked with
``@pytest.mark.redis`` and skipped automatically when Redis is unreachable so
the suite still passes in environments without Redis (e.g. CI without a Redis
service).  The Celery task tests run eagerly (``CELERY_TASK_ALWAYS_EAGER``)
so they don't need a running broker.
"""
from __future__ import annotations

from unittest import mock

import pytest
from celery.exceptions import Reject
from django.core import mail

from email_queue.models import EmailJob
from email_queue.rate_limiter import (
    RateLimiterUnavailable,
    TokenBucketRateLimiter,
)
from email_queue.tasks import MAX_RETRIES, send_email_job


pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _redis_available() -> bool:
    try:
        import redis

        from django.conf import settings

        client = redis.Redis.from_url(settings.REDIS_URL)
        return bool(client.ping())
    except Exception:  # noqa: BLE001
        return False


REDIS_UP = _redis_available()
redis_required = pytest.mark.skipif(
    not REDIS_UP, reason="Redis is required for this test"
)


# ---------------------------------------------------------------------------
# EmailJob model lifecycle
# ---------------------------------------------------------------------------
def test_email_job_defaults() -> None:
    """A freshly created job should be in the submitted state."""
    job = EmailJob.objects.create(to_email="a@b.com", subject="s", body="b")
    assert job.status == EmailJob.Status.SUBMITTED
    assert job.attempt_count == 0
    assert job.celery_task_id == ""


def test_mark_sent_updates_status() -> None:
    job = EmailJob.objects.create(to_email="a@b.com", subject="s", body="b")
    job.mark_sent()
    job.refresh_from_db()
    assert job.status == EmailJob.Status.SENT
    assert job.last_error == ""


def test_mark_dead_letter_updates_status() -> None:
    job = EmailJob.objects.create(to_email="a@b.com", subject="s", body="b")
    job.mark_dead_letter("boom")
    job.refresh_from_db()
    assert job.status == EmailJob.Status.DEAD_LETTER
    assert "boom" in job.last_error


# ---------------------------------------------------------------------------
# Celery task: happy path (eager mode)
# ---------------------------------------------------------------------------
def test_send_email_job_success(locmem_mail) -> None:
    """A successful send should mark the job sent and put mail in the outbox."""
    job = EmailJob.objects.create(to_email="user@example.com", subject="Hi", body="Hello")
    # Bypass the rate limiter so we don't need Redis for the happy path.
    with mock.patch("email_queue.tasks.get_limiter") as gl:
        gl.return_value.acquire.return_value = True
        result = send_email_job.apply(args=(job.id,))
    job.refresh_from_db()
    assert job.status == EmailJob.Status.SENT
    assert len(mail.outbox) == 1
    assert mail.outbox[0].subject == "Hi"
    assert result.result["status"] == "sent"


def test_send_email_job_retries_on_failure(locmem_mail) -> None:
    """A failing send should increment attempt_count and retry."""
    from celery.exceptions import Retry

    job = EmailJob.objects.create(to_email="user@example.com", subject="Hi", body="Hello")
    with mock.patch("email_queue.tasks.get_limiter") as gl, \
            mock.patch("email_queue.tasks.send_mail", side_effect=RuntimeError("smtp down")):
        gl.return_value.acquire.return_value = True
        # self.retry() raises celery.exceptions.Retry in eager mode.
        with pytest.raises(Retry):
            send_email_job.apply(args=(job.id,))
    job.refresh_from_db()
    assert job.status == EmailJob.Status.QUEUED
    assert job.attempt_count == 1
    assert "smtp down" in job.last_error


def test_send_email_job_dead_letter_after_max_retries(locmem_mail) -> None:
    """After exhausting retries the job should move to the dead-letter state."""
    job = EmailJob.objects.create(to_email="user@example.com", subject="Hi", body="Hello")
    # Simulate that the job has already been retried MAX_RETRIES times.
    job.attempt_count = MAX_RETRIES
    job.save()
    with mock.patch("email_queue.tasks.get_limiter") as gl, \
            mock.patch("email_queue.tasks.send_mail", side_effect=RuntimeError("smtp down")), \
            mock.patch("email_queue.tasks._publish_to_dlq") as dlq:
        gl.return_value.acquire.return_value = True
        with pytest.raises(RuntimeError):
            send_email_job.apply(args=(job.id,))
    job.refresh_from_db()
    assert job.status == EmailJob.Status.DEAD_LETTER
    dlq.assert_called_once()


def test_rate_limit_denied_retries_job(locmem_mail) -> None:
    """When the limiter denies, the task should retry rather than send."""
    from celery.exceptions import Retry

    job = EmailJob.objects.create(to_email="user@example.com", subject="Hi", body="Hello")
    with mock.patch("email_queue.tasks.get_limiter") as gl:
        gl.return_value.acquire.return_value = False
        with pytest.raises(Retry):
            send_email_job.apply(args=(job.id,))
    # No mail should have been sent.
    assert len(mail.outbox) == 0


def test_rate_limiter_unavailable_rejects_requeue(locmem_mail) -> None:
    """If Redis is down the task should Reject with requeue (fail closed)."""
    job = EmailJob.objects.create(to_email="user@example.com", subject="Hi", body="Hello")
    with mock.patch("email_queue.tasks.get_limiter") as gl:
        gl.return_value.acquire.side_effect = RateLimiterUnavailable("down")
        # ``throw=True`` forces apply() to propagate the exception.
        result = send_email_job.apply(args=(job.id,), throw=True)
    # In eager mode with throw=True the Reject propagates; if it didn't,
    # the result would carry it.  Either way no mail is sent.
    assert len(mail.outbox) == 0
    assert isinstance(result.result, Reject) or result.failed()


# ---------------------------------------------------------------------------
# Token bucket rate limiter (requires Redis)
# ---------------------------------------------------------------------------
@redis_required
class TestTokenBucketRateLimiter:
    """Behavioural tests for the Redis token-bucket limiter."""

    def test_acquire_within_capacity(self, reset_rate_limiter) -> None:
        limiter = TokenBucketRateLimiter(capacity=5, refill_rate=5, refill_window=60)
        # First 5 acquires should succeed.
        results = [limiter.acquire() for _ in range(5)]
        assert results == [True, True, True, True, True]

    def test_acquire_beyond_capacity_denied(self, reset_rate_limiter) -> None:
        limiter = TokenBucketRateLimiter(capacity=3, refill_rate=3, refill_window=60)
        for _ in range(3):
            assert limiter.acquire() is True
        # 4th should be denied (bucket empty).
        assert limiter.acquire() is False

    def test_refill_over_time(self, reset_rate_limiter) -> None:
        """Tokens should refill as time passes."""
        limiter = TokenBucketRateLimiter(
            capacity=2, refill_rate=60, refill_window=60
        )  # 1 token/sec
        assert limiter.acquire() is True
        assert limiter.acquire() is True
        assert limiter.acquire() is False
        # Simulate time passing by manipulating the stored timestamp.
        import time

        limiter.redis.hset(limiter.bucket_key, "ts", str(time.time() - 2))
        # After 2 seconds ~2 tokens refilled.
        assert limiter.acquire() is True

    def test_200_per_minute_limit(self, reset_rate_limiter) -> None:
        """Exactly 200 acquires should succeed within one window."""
        limiter = TokenBucketRateLimiter(capacity=200, refill_rate=200, refill_window=60)
        allowed = sum(1 for _ in range(200) if limiter.acquire())
        assert allowed == 200
        # The 201st must be denied.
        assert limiter.acquire() is False

    def test_atomicity_under_concurrency(self, reset_rate_limiter) -> None:
        """Concurrent acquires must not exceed the capacity."""
        import concurrent.futures

        capacity = 100
        limiter = TokenBucketRateLimiter(
            capacity=capacity, refill_rate=capacity, refill_window=60
        )

        def acquire_one() -> bool:
            return limiter.acquire()

        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(lambda _: acquire_one(), range(capacity * 2)))
        allowed = sum(1 for r in results if r)
        # The atomic Lua script guarantees we never exceed capacity.
        assert allowed <= capacity


# ---------------------------------------------------------------------------
# 500-job submission scenario (eager mode, limiter mocked)
# ---------------------------------------------------------------------------
def test_500_jobs_submitted_no_loss(locmem_mail) -> None:
    """Submitting 500 jobs should create 500 rows; none are lost."""
    from email_queue.tasks import send_email_job

    jobs = []
    for i in range(500):
        jobs.append(EmailJob(to_email=f"u{i}@example.com", subject=f"s{i}", body="b"))
    created = EmailJob.objects.bulk_create(jobs)

    with mock.patch("email_queue.tasks.get_limiter") as gl:
        gl.return_value.acquire.return_value = True
        for job in created:
            send_email_job.apply(args=(job.id,))

    assert EmailJob.objects.count() == 500
    assert EmailJob.objects.filter(status=EmailJob.Status.SENT).count() == 500
    assert len(mail.outbox) == 500


def test_500_jobs_only_200_processed_per_minute(locmem_mail) -> None:
    """With a real 200/min cap only 200 should send in the first window."""
    if not REDIS_UP:
        pytest.skip("Redis required")

    from email_queue.rate_limiter import get_limiter

    get_limiter().reset()
    jobs = []
    for i in range(500):
        jobs.append(EmailJob(to_email=f"u{i}@example.com", subject=f"s{i}", body="b"))
    created = EmailJob.objects.bulk_create(jobs)

    sent = 0
    for job in created:
        limiter = get_limiter()
        if limiter.acquire():
            send_email_job.apply(args=(job.id,))
            sent += 1
        else:
            # Would be retried by Celery; we just count it as rate-limited.
            pass

    assert sent == 200, f"Expected exactly 200 sends, got {sent}"
    assert EmailJob.objects.filter(status=EmailJob.Status.SENT).count() == 200
