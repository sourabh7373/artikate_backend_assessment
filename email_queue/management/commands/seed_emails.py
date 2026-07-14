"""Management command to submit a batch of email jobs.

Usage::

    python manage.py seed_emails --count=500

This creates ``count`` :class:`EmailJob` rows and enqueues a Celery task for
each one.  With the rate limiter set to 200/min only ~200 will be processed in
the first minute; the rest wait for tokens to refill.
"""
from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from email_queue.models import EmailJob
from email_queue.tasks import send_email_job


class Command(BaseCommand):
    help = "Submit a batch of email jobs to demonstrate the rate limiter."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--count", type=int, default=500, help="Number of jobs to submit.")
        parser.add_argument(
            "--domain", type=str, default="example.com", help="Recipient domain."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        count = options["count"]
        domain = options["domain"]
        jobs: list[EmailJob] = []
        for i in range(count):
            jobs.append(
                EmailJob(
                    to_email=f"user{i + 1}@{domain}",
                    subject=f"Test email {i + 1}",
                    body=f"This is test email number {i + 1}.",
                )
            )
        created = EmailJob.objects.bulk_create(jobs)

        task_ids: list[str] = []
        for job in created:
            result = send_email_job.delay(job.id)
            job.mark_queued(result.id)
            task_ids.append(result.id)

        self.stdout.write(
            self.style.SUCCESS(f"Submitted {count} email jobs ({len(task_ids)} tasks).")
        )
