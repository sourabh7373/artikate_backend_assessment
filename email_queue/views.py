"""Views for the email queue application.

Provides a small REST surface to submit email jobs and inspect their status.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from email_queue.models import EmailJob
from email_queue.tasks import send_email_job

logger = logging.getLogger(__name__)


@csrf_exempt
@require_POST
def submit_email(request: HttpRequest) -> JsonResponse:
    """Submit a new email job for asynchronous sending.

    Request body (JSON)::

        {"to": "user@example.com", "subject": "Hi", "body": "Hello"}
    """
    try:
        data: dict[str, Any] = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    to_email = data.get("to")
    subject = data.get("subject", "")
    body = data.get("body", "")

    if not to_email or not subject:
        return JsonResponse({"error": "Fields 'to' and 'subject' are required"}, status=400)

    job = EmailJob.objects.create(
        to_email=to_email,
        subject=subject,
        body=body,
        status=EmailJob.Status.SUBMITTED,
    )
    result = send_email_job.delay(job.id)
    job.mark_queued(result.id)
    logger.info("Submitted email job %s (task %s)", job.id, result.id)
    return JsonResponse({"job_id": job.id, "task_id": result.id, "status": job.status})


@require_GET
def job_status(request: HttpRequest, job_id: int) -> JsonResponse:
    """Return the current status of an email job."""
    try:
        job = EmailJob.objects.get(pk=job_id)
    except EmailJob.DoesNotExist:
        return JsonResponse({"error": "Not found"}, status=404)
    return JsonResponse(
        {
            "job_id": job.id,
            "status": job.status,
            "attempt_count": job.attempt_count,
            "last_error": job.last_error,
            "to_email": job.to_email,
            "subject": job.subject,
        }
    )


@require_GET
def job_stats(request: HttpRequest) -> JsonResponse:
    """Return aggregate counts per status (useful for the assessment demo)."""
    counts: dict[str, int] = {}
    for status, _label in EmailJob.Status.choices:
        counts[status] = EmailJob.objects.filter(status=status).count()
    return JsonResponse({"counts": counts, "total": EmailJob.objects.count()})


def healthz(request: HttpRequest) -> HttpResponse:
    """Simple liveness probe."""
    return HttpResponse("ok")
