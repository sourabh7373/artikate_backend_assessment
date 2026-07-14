"""Models for the email queue application."""
from __future__ import annotations

from django.db import models


class EmailJob(models.Model):
    """A single email to be sent asynchronously via Celery.

    The model is the source of truth for job state.  The Celery task reads and
    updates this row so the status is observable even if the worker crashes.
    """

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        QUEUED = "queued", "Queued"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        DEAD_LETTER = "dead_letter", "Dead Letter"

    to_email = models.EmailField()
    subject = models.CharField(max_length=255)
    body = models.TextField()
    from_email = models.EmailField(default="noreply@artikate.example")

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SUBMITTED,
        db_index=True,
    )

    celery_task_id = models.CharField(max_length=255, blank=True, default="")
    attempt_count = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    next_attempt_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["status", "next_attempt_at"],
                name="emailjob_status_next_idx",
            ),
        ]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"EmailJob#{self.pk} -> {self.to_email} [{self.status}]"

    def mark_queued(self, task_id: str) -> None:
        """Record that the job has been handed to Celery."""
        self.status = self.Status.QUEUED
        self.celery_task_id = task_id
        self.save(update_fields=["status", "celery_task_id", "updated_at"])

    def mark_sent(self) -> None:
        """Record successful delivery."""
        self.status = self.Status.SENT
        self.last_error = ""
        self.next_attempt_at = None
        self.save(update_fields=["status", "last_error", "next_attempt_at", "updated_at"])

    def mark_retry(self, error: str, next_attempt_at) -> None:  # noqa: ANN001
        """Record a failed attempt that will be retried."""
        self.status = self.Status.QUEUED
        self.attempt_count += 1
        self.last_error = error[:2000]
        self.next_attempt_at = next_attempt_at
        self.save(
            update_fields=[
                "status",
                "attempt_count",
                "last_error",
                "next_attempt_at",
                "updated_at",
            ]
        )

    def mark_dead_letter(self, error: str) -> None:
        """Move the job to the dead-letter state after exhausting retries."""
        self.status = self.Status.DEAD_LETTER
        self.last_error = error[:2000]
        self.next_attempt_at = None
        self.save(update_fields=["status", "last_error", "next_attempt_at", "updated_at"])
