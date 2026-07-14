"""ASGI entry point for the Artikate backend assessment.

The ASGI application is provided so the project can run under an async server
(uvicorn/daphne).  The multi-tenant middleware uses :class:`contextvars.ContextVar`
which is safe across async tasks, unlike thread-local storage.
"""
from __future__ import annotations

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_asgi_application()
