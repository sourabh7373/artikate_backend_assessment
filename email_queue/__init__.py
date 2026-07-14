# Email queue application.
#
# Provides an asynchronous email sending pipeline backed by Celery + Redis with:
# * an EmailJob model tracking the lifecycle of each job,
# * Celery tasks with exponential backoff and a dead-letter queue,
# * a Redis token-bucket rate limiter implemented with a Lua script for atomicity.
