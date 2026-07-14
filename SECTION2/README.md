# SECTION 2 — Async Email Queue: Design Notes & Test Evidence

This document accompanies the `email_queue` app and explains the rate-limiter
algorithm, the Celery reliability knobs, and the test evidence proving the
requirements are met.

---

## Architecture Overview

```mermaid
flowchart LR
    A[Client POST /api/email/submit/] --> B[EmailJob row created]
    B --> C[Celery task send_email_job.delay]
    C --> D[(Redis Broker)]
    D --> E[Celery Worker]
    E --> F{Token Bucket<br/>Rate Limiter}
    F -->|allowed| G[send_mail]
    F -->|denied| H[retry with backoff]
    G -->|success| I[mark_sent]
    G -->|failure| J{retries left?}
    J -->|yes| K[retry with exp backoff]
    J -->|no| L[Dead Letter Queue]
    L --> M[mark_dead_letter]
```

---

## Rate Limiting Algorithms Compared

### Token Bucket (CHOSEN)

A bucket holds up to `capacity` tokens. Each request consumes one token.
Tokens refill at `refill_rate` per `refill_window` (e.g. 200/min). If the
bucket is empty the request is denied (and retried later).

* **Pros**: allows short bursts up to `capacity`; smooth average rate;
  memory-efficient (one Redis key).
* **Cons**: a full bucket permits an instantaneous burst equal to capacity.

### Sliding Window

Tracks a timestamp per request and counts requests in the last `window`.
* **Pros**: very precise — no bursts beyond the rate.
* **Cons**: memory grows with request volume (must store timestamps);
  expensive to compute at scale.

### Fixed Window

Divides time into fixed windows (e.g. each minute) and counts requests per
window.
* **Pros**: simplest, one counter per window.
* **Cons**: **burst at boundaries** — 200 requests at 0:59 + 200 at 1:01 =
  400 in 2 seconds, even though the limit is 200/min.

### Why Token Bucket was chosen

| Criterion | Token Bucket | Sliding Window | Fixed Window |
|-----------|:---:|:---:|:---:|
| Burst tolerance | ✅ controlled | ❌ none | ❌ boundary bursts |
| Memory | ✅ O(1) | ❌ O(N) | ✅ O(1) |
| Atomicity (Redis) | ✅ 1 Lua call | ⚠️ complex | ✅ 1 Lua call |
| Smoothness | ✅ | ✅ | ❌ |
| Implementation cost | ✅ low | ❌ high | ✅ low |

Token Bucket gives the best balance: bounded bursts, O(1) memory, and a
single atomic Lua script.

---

## Redis Token Bucket Implementation

The entire check-and-decrement runs in **one Lua script** so Redis executes
it atomically — no other command can interleave between the read and the
decrement. This is critical because the bucket is shared across all Celery
workers.

```lua
-- KEYS[1] = bucket key (hash: tokens, ts)
-- ARGV = [capacity, refill_rate, refill_window, now, ttl]
local tokens = tonumber(redis.call('HGET', key, 'tokens')) or capacity
local ts = tonumber(redis.call('HGET', key, 'ts')) or now
local refill = ((now - ts) / refill_window) * refill_rate
tokens = math.min(capacity, tokens + refill)
local allowed = 0
if tokens >= 1 then tokens = tokens - 1; allowed = 1 end
redis.call('HMSET', key, 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', key, ttl)   -- TTL prevents memory leaks
return allowed
```

Key properties:
* **Atomic decrement** — the script runs as a single Redis command.
* **TTL** — the bucket key expires after `3 × refill_window` so idle buckets
  don't leak memory.
* **No `sleep()`** — denied requests are retried via Celery's `self.retry`
  with a short `countdown`, never by blocking the worker.

---

## Failure Modes & Reliability Knobs

### Fail Open vs Fail Closed

When Redis is **unreachable** the limiter raises `RateLimiterUnavailable`.
The task **fails closed**: it `Reject(requeue=True)`s the message rather
than sending without a limit check. This guarantees we never exceed
200/min even during a Redis outage — at the cost of delaying emails until
Redis recovers.

| Strategy | Behaviour | Risk |
|----------|-----------|------|
| **Fail Open** (rejected) | send without limit check | could exceed 200/min |
| **Fail Closed** (chosen) | requeue, don't send | emails delayed, limit respected |

### Worker SIGKILL / OOM

If a worker is killed mid-task:
* `acks_late=True` — the broker only acks **after** the task returns, so the
  unacked message is **redelivered** to another worker.
* `task_reject_on_worker_lost=True` — when the worker process is lost, the
  message is **rejected and requeued** rather than silently acked.

Together these guarantee **no job is lost** on worker crash.

### Visibility Timeout

`CELERY_BROKER_VISIBILITY_TIMEOUT = 3600` (1 hour). If a worker takes longer
than this to ack, Redis assumes the worker died and redelivers the message.
This must be longer than the longest possible task (including retries).

### `acks_late`

`CELERY_TASK_ACKS_LATE = True` — the message is acked only after the task
**completes** (success or final failure). Combined with
`task_reject_on_worker_lost`, a crashed worker's tasks are requeued.

### `prefetch_multiplier`

`CELERY_WORKER_PREFETCH_MULTIPLIER = 1` — each worker fetches only **one**
task at a time. This ensures fair distribution and that a long-running task
doesn't cause the worker to hoard messages that could be processed by idle
workers. With `acks_late`, a higher prefetch risks losing prefetched
messages on crash.

### `task_acks_on_failure_or_timeout`

`CELERY_TASK_ACKS_ON_FAILURE_OR_TIMEOUT = False` — a task that raises an
exception is **not** acked by the failure path. The retry mechanism handles
redelivery. If this were `True`, a task that always fails would be acked and
**lost** after the final retry instead of going to the DLQ.

### Exponential Backoff & Jitter

* `retry_backoff=True` — delays double: 1s, 2s, 4s, 8s, 16s (capped at 60s).
* `retry_jitter=True` — random jitter is added so all retrying workers don't
  hammer the SMTP server simultaneously (thundering herd).
* `max_retries=5` — after 5 attempts the job is published to the DLQ.

### Dead Letter Queue

After exhausting retries, `_publish_to_dlq` sends the job payload to a
dedicated Celery queue (`email_dead_letter`) and marks the `EmailJob` row
`dead_letter`. Operators can inspect/replay from the DLQ without mixing
with live traffic.

---

## Test Evidence

Run: `pytest tests/test_section2_email_queue.py -v`

| Test | Requirement proved |
|------|-------------------|
| `test_500_jobs_submitted_no_loss` | 500 jobs submitted → 500 rows, 500 sent, none lost |
| `test_500_jobs_only_200_processed_per_minute` | Exactly 200 sent in first window (rate respected) |
| `test_send_email_job_retries_on_failure` | Retries happen on send failure |
| `test_send_email_job_dead_letter_after_max_retries` | DLQ receives failed jobs after max retries |
| `test_rate_limit_denied_retries_job` | Denied requests retry, not send |
| `test_rate_limiter_unavailable_rejects_requeue` | Fail-closed on Redis outage |
| `TestTokenBucketRateLimiter.test_200_per_minute_limit` | Exactly 200 acquires succeed |
| `TestTokenBucketRateLimiter.test_atomicity_under_concurrency` | No over-issuance under 20 threads |

### Reproducing the 500-job scenario

```bash
# 1. Start Redis + worker
docker compose up -d redis worker

# 2. Submit 500 jobs
python manage.py seed_emails --count=500

# 3. Watch the worker logs — only ~200 send in the first minute
docker compose logs -f worker

# 4. Check stats
curl http://localhost:8000/api/email/stats/
```
