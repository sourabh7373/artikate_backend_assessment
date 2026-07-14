"""Redis token-bucket rate limiter.

The limiter enforces a maximum number of email sends per time window
(default 200/minute) using a single atomic Redis Lua script.  Atomicity is
essential because the bucket is shared across all Celery workers: a
read-modify-write cycle split across multiple commands would race and allow
the limit to be exceeded.

Algorithm (token bucket)
------------------------
* The bucket holds at most ``capacity`` tokens.
* Tokens are refilled at ``refill_rate`` per ``refill_window`` seconds.
* Each ``acquire()`` call:
    1. computes the number of tokens to add since the last refill,
    2. clamps the bucket to ``capacity``,
    3. if ``tokens >= 1`` decrements by one and returns ``1`` (allowed),
       otherwise returns ``0`` (denied).
* The bucket key has a TTL so stale buckets expire and don't leak memory.

The whole sequence runs inside ``EVALSHA`` so Redis executes it atomically --
no other command can interleave between the read and the decrement.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import redis
from django.conf import settings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lua script
# ---------------------------------------------------------------------------
# KEYS[1] = bucket key (a Redis hash with fields "tokens" and "ts")
# ARGV[1] = capacity (max tokens)
# ARGV[2] = refill_rate (tokens per refill window)
# ARGV[3] = refill_window_seconds
# ARGV[4] = now (unix seconds, float passed as string)
# ARGV[5] = ttl_seconds (key expiry)
#
# Returns: 1 if allowed (token consumed), 0 if denied.
LUA_TOKEN_BUCKET = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill_rate = tonumber(ARGV[2])
local refill_window = tonumber(ARGV[3])
local now = tonumber(ARGV[4])
local ttl = tonumber(ARGV[5])

local tokens = tonumber(redis.call('HGET', key, 'tokens'))
local ts = tonumber(redis.call('HGET', key, 'ts'))

if tokens == nil then
    tokens = capacity
    ts = now
end

-- tokens to add since last refill
local elapsed = now - ts
if elapsed < 0 then elapsed = 0 end
local refill_amount = (elapsed / refill_window) * refill_rate
tokens = tokens + refill_amount

-- clamp to capacity
if tokens > capacity then tokens = capacity end

local allowed = 0
if tokens >= 1 then
    tokens = tokens - 1
    allowed = 1
end

redis.call('HMSET', key, 'tokens', tostring(tokens), 'ts', tostring(now))
redis.call('EXPIRE', key, ttl)

return allowed
"""


class TokenBucketRateLimiter:
    """Atomic Redis token-bucket rate limiter.

    The limiter is safe to share across processes and threads because the
    token bookkeeping happens inside a single Lua script executed by Redis.
    """

    def __init__(
        self,
        redis_client: redis.Redis | None = None,
        bucket_key: str | None = None,
        capacity: int | None = None,
        refill_rate: int | None = None,
        refill_window: int | None = None,
    ) -> None:
        self.redis = redis_client or self._default_redis()
        self.bucket_key = bucket_key or settings.EMAIL_RATE_LIMIT_BUCKET_KEY
        self.capacity = capacity or settings.EMAIL_RATE_LIMIT_CAPACITY
        self.refill_rate = refill_rate or settings.EMAIL_RATE_LIMIT_REFILL_RATE
        self.refill_window = refill_window or settings.EMAIL_RATE_LIMIT_REFILL_WINDOW_SECONDS
        # TTL: a few refill windows so the bucket survives idle periods but
        # eventually expires to avoid leaking memory.
        self.ttl_seconds = self.refill_window * 3
        self._sha: str | None = None
        self._register_script()

    @staticmethod
    def _default_redis() -> redis.Redis:
        """Build a Redis client from ``REDIS_URL``."""
        return redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)

    def _register_script(self) -> None:
        """Load the Lua script into Redis and cache its SHA digest."""
        try:
            self._sha = self.redis.script_load(LUA_TOKEN_BUCKET)
        except redis.RedisError:
            # Redis unavailable at import time -- we'll try EVAL on first use.
            self._sha = None
            logger.warning("Could not load token-bucket Lua script; will fall back to EVAL")

    def acquire(self) -> bool:
        """Attempt to consume one token.

        Returns:
            ``True`` if a token was consumed (the action is allowed),
            ``False`` if the bucket is empty (rate limit exceeded).

        Raises:
            :class:`RateLimiterUnavailable` if Redis is unreachable.  The
            caller decides whether to fail-open or fail-closed.
        """
        now = time.time()
        args = [
            str(self.capacity),
            str(self.refill_rate),
            str(self.refill_window),
            f"{now:.6f}",
            str(self.ttl_seconds),
        ]
        try:
            if self._sha is not None:
                result = self.redis.evalsha(self._sha, 1, self.bucket_key, *args)
            else:
                result = self.redis.eval(LUA_TOKEN_BUCKET, 1, self.bucket_key, *args)
        except redis.NoScriptError:
            # Script was evicted (e.g. Redis restarted). Reload and retry once.
            self._sha = self.redis.script_load(LUA_TOKEN_BUCKET)
            result = self.redis.evalsha(self._sha, 1, self.bucket_key, *args)
        except redis.RedisError as exc:
            raise RateLimiterUnavailable(str(exc)) from exc
        return bool(int(result))

    def reset(self) -> None:
        """Delete the bucket (used by tests to start from a full bucket)."""
        try:
            self.redis.delete(self.bucket_key)
        except redis.RedisError:
            logger.warning("Could not reset token bucket", exc_info=True)

    def available_tokens(self) -> float:
        """Return the approximate number of tokens currently in the bucket."""
        try:
            raw = self.redis.hgetall(self.bucket_key)
        except redis.RedisError:
            return float(self.capacity)
        if not raw:
            return float(self.capacity)
        tokens = float(raw.get("tokens", self.capacity))
        ts = float(raw.get("ts", time.time()))
        elapsed = max(0.0, time.time() - ts)
        refill = (elapsed / self.refill_window) * self.refill_rate
        return min(self.capacity, tokens + refill)


class RateLimiterUnavailable(RuntimeError):
    """Raised when Redis is unreachable and the rate limit cannot be checked."""


# ---------------------------------------------------------------------------
# Celery integration: a per-task rate limiter gate.
# ---------------------------------------------------------------------------
def configure_celery_rate_limit(celery_app: Any) -> None:
    """Attach a shared limiter instance to the Celery app.

    Tasks call :func:`get_limiter` to access the singleton rather than
    constructing a new Redis connection per call.
    """
    celery_app._email_rate_limiter = TokenBucketRateLimiter()


def get_limiter() -> TokenBucketRateLimiter:
    """Return the shared :class:`TokenBucketRateLimiter` instance."""
    from config.celery import app as celery_app

    limiter = getattr(celery_app, "_email_rate_limiter", None)
    if limiter is None:
        limiter = TokenBucketRateLimiter()
        celery_app._email_rate_limiter = limiter
    return limiter
