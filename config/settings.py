"""Django settings for the Artikate backend assessment.

The settings are intentionally split into clearly labelled sections so the
reviewer can follow the reasoning behind each decision.  Environment variables
are read with sensible defaults so the project runs locally with SQLite and
Redis, and inside Docker Compose with PostgreSQL and Redis.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool = False) -> bool:
    """Return a boolean from an environment variable."""
    return os.environ.get(name, str(default)).lower() in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# Core security
# ---------------------------------------------------------------------------
SECRET_KEY: str = os.environ.get(
    "SECRET_KEY", "django-insecure-artikate-assessment-development-only-key"
)
DEBUG: bool = _env_bool("DEBUG", True)
ALLOWED_HOSTS: list[str] = os.environ.get(
    "ALLOWED_HOSTS", "localhost,127.0.0.1,0.0.0.0,.example.com"
).split(",")


# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
INSTALLED_APPS: list[str] = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party
    "silk",
    "django_extensions",
    # Local apps
    "orders",
    "email_queue",
    "tenants",
]

MIDDLEWARE: list[str] = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Multi-tenant isolation must run *before* view code so the tenant is set
    # on the contextvar before any ORM query is evaluated.
    "tenants.middleware.TenantMiddleware",
    # django-silk profiling middleware (only active when SILK_ENABLED).
    "silk.middleware.SilkyMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES: list[dict[str, Any]] = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
# SQLite is used for tests and quick local runs; PostgreSQL is used in Docker.
if _env_bool("USE_SQLITE_FOR_TESTS", True) and not os.environ.get("DATABASE_URL"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
else:
    db_url = os.environ.get("DATABASE_URL", "postgres://artikate:artikate@localhost:5432/artikate")
    # Minimal URL parsing so we don't need an extra dependency.
    from urllib.parse import urlparse

    parsed = urlparse(db_url)
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": parsed.path.lstrip("/"),
            "USER": parsed.username or "artikate",
            "PASSWORD": parsed.password or "artikate",
            "HOST": parsed.hostname or "localhost",
            "PORT": str(parsed.port or 5432),
        }
    }


# ---------------------------------------------------------------------------
# Auth / password validation
# ---------------------------------------------------------------------------
AUTH_PASSWORD_VALIDATORS: list[dict[str, str]] = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# ---------------------------------------------------------------------------
# Internationalisation
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True


# ---------------------------------------------------------------------------
# Static files
# ---------------------------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"


DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# ---------------------------------------------------------------------------
# django-silk profiler
# ---------------------------------------------------------------------------
SILK_PATH = "silk/"
SILK_PYTHON_PROFILER = True
SILK_INTERCEPT_PERCENT = int(os.environ.get("SILK_INTERCEPT_PERCENT", "100"))
SILK_MAX_RECORDED_REQUESTS = 10_000


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND", "django.core.mail.backends.locmem.EmailBackend"
)
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "noreply@artikate.example")


# ---------------------------------------------------------------------------
# Celery
# ---------------------------------------------------------------------------
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")
CELERY_TIMEZONE = TIME_ZONE
CELERY_ENABLE_UTC = True

# Reliability knobs for the email queue.
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_ACKS_ON_FAILURE_OR_TIMEOUT = False
CELERY_BROKER_VISIBILITY_TIMEOUT = 3600

# Retry / backoff defaults (overridden per-task where needed).
CELERY_TASK_DEFAULT_RETRY_DELAY = 1
CELERY_TASK_MAX_RETRY_DELAY = 60

# Dead-letter queue configuration.
CELERY_EMAIL_DLQ_QUEUE = "email_dead_letter"

# Allow tests to run tasks synchronously when requested.
CELERY_TASK_ALWAYS_EAGER = _env_bool("CELERY_TASK_ALWAYS_EAGER", False)
CELERY_TASK_EAGER_PROPAGATES = True


# ---------------------------------------------------------------------------
# Email queue / rate limiter
# ---------------------------------------------------------------------------
EMAIL_RATE_LIMIT_CAPACITY = int(os.environ.get("EMAIL_RATE_LIMIT_CAPACITY", "200"))
EMAIL_RATE_LIMIT_REFILL_RATE = int(os.environ.get("EMAIL_RATE_LIMIT_REFILL_RATE", "200"))
EMAIL_RATE_LIMIT_REFILL_WINDOW_SECONDS = int(
    os.environ.get("EMAIL_RATE_LIMIT_REFILL_WINDOW_SECONDS", "60")
)
EMAIL_RATE_LIMIT_BUCKET_KEY = os.environ.get("EMAIL_RATE_LIMIT_BUCKET_KEY", "email_token_bucket")
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
LOGGING: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "[{asctime}] {levelname} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "verbose"},
    },
    "loggers": {
        "django": {"level": "INFO", "handlers": ["console"], "propagate": False},
        "orders": {"level": "INFO", "handlers": ["console"], "propagate": False},
        "email_queue": {"level": "INFO", "handlers": ["console"], "propagate": False},
        "tenants": {"level": "INFO", "handlers": ["console"], "propagate": False},
    },
    "root": {"level": "WARNING", "handlers": ["console"]},
}
