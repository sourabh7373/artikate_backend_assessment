# Artikate Backend Assessment

A production-quality Django 5 / Python 3.12 backend demonstrating three
core engineering competencies:

| Section | Topic | Highlights |
|---------|-------|------------|
| **1** | Diagnose a Broken System | N+1 query problem, django-silk profiling, `select_related`/`prefetch_related`/`annotate`/`aggregate` optimisation |
| **2** | Async Email Queue | Celery + Redis, token-bucket rate limiter (Lua script), exponential backoff, dead-letter queue |
| **3** | Multi-Tenant Isolation | `ContextVar`-based tenant scoping, auto-filtering manager, middleware |

---

## Tech Stack

- **Python 3.12**
- **Django 5**
- **PostgreSQL** (SQLite for tests)
- **Redis**
- **Celery**
- **pytest** + pytest-django
- **django-silk** (profiler)
- **Docker Compose**

---

## Project Structure

```
artikate_backend_assessment/
├── README.md
├── DESIGN.md
├── ANSWERS.md
├── requirements.txt
├── docker-compose.yml
├── Dockerfile
├── .env.example
├── pyproject.toml
├── manage.py
├── config/                  # Django project (settings, urls, celery, wsgi/asgi)
│   ├── __init__.py
│   ├── settings.py
│   ├── urls.py
│   ├── celery.py
│   ├── wsgi.py
│   └── asgi.py
├── orders/                  # Section 1 — N+1 query problem
│   ├── models.py
│   ├── managers.py
│   ├── services.py          # build_summary_slow() & build_summary_fast()
│   ├── views.py
│   ├── urls.py
│   ├── admin.py
│   └── migrations/
├── email_queue/             # Section 2 — async email queue
│   ├── models.py
│   ├── tasks.py             # Celery task, retry, DLQ
│   ├── rate_limiter.py      # Redis token bucket (Lua script)
│   ├── views.py
│   ├── urls.py
│   ├── admin.py
│   └── migrations/
├── tenants/                 # Section 3 — multi-tenant isolation
│   ├── models.py
│   ├── managers.py          # TenantManager / TenantQuerySet
│   ├── context.py           # ContextVar tenant storage
│   ├── middleware.py       # TenantMiddleware
│   ├── views.py
│   ├── urls.py
│   ├── admin.py
│   └── migrations/
├── tests/                   # pytest test suite
│   ├── conftest.py
│   ├── test_section1_orders.py
│   ├── test_section2_email_queue.py
│   └── test_section3_tenants.py
├── SECTION1/
│   └── incident_log.md
├── SECTION2/
│   └── README.md
└── SECTION3/
    └── README.md
```

---

## Quick Start (Local, < 5 minutes)

### Prerequisites

- Python 3.12+
- Redis (or Docker for Redis)
- (Optional) PostgreSQL — SQLite is used by default for local/tests

### 1. Clone & create a virtual environment

```bash
cd artikate_backend_assessment
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Defaults use SQLite + local Redis — edit if needed.
```

### 3. Run migrations & seed demo data

```bash
python manage.py migrate
python manage.py seed_orders --customers=20 --orders=100 --items=5 --clear
```

### 4. Run the development server

```bash
python manage.py runserver
```

The API is now available at `http://localhost:8000/`.

---

## Redis

### Start Redis with Docker

```bash
docker run -d --name redis -p 6379:6379 redis:7-alpine
```

### Or via Docker Compose (see below)

The email queue's rate limiter requires Redis. Tests that need Redis are
automatically skipped if Redis is unavailable.

---

## Docker Compose (PostgreSQL + Redis + Celery)

Start the full stack — PostgreSQL, Redis, web, worker, beat, and Flower:

```bash
docker compose up --build
```

Services:

| Service | Port | Purpose |
|---------|------|---------|
| `db` | 5432 | PostgreSQL |
| `redis` | 6379 | Redis (broker + rate limiter) |
| `web` | 8000 | Django dev server |
| `worker` | — | Celery worker |
| `beat` | — | Celery beat scheduler |
| `flower` | 5555 | Celery monitoring UI |

### Run migrations inside Docker

```bash
docker compose exec web python manage.py migrate
docker compose exec web python manage.py seed_orders --clear
```

---

## PostgreSQL

The project defaults to **SQLite** for local development and tests. To use
PostgreSQL, set `DATABASE_URL` in `.env`:

```bash
DATABASE_URL=postgres://artikate:artikate@localhost:5432/artikate
USE_SQLITE_FOR_TESTS=false
```

Or simply use Docker Compose, which configures PostgreSQL automatically.

---

## Migrations

```bash
# Apply migrations
python manage.py migrate

# Create a new migration after model changes
python manage.py makemigrations

# Inside Docker
docker compose exec web python manage.py migrate
```

---

## Runserver

```bash
python manage.py runserver
# → http://localhost:8000/
```

---

## Celery Worker

```bash
# Local (requires Redis running)
celery -A config worker --loglevel=info --concurrency=4

# Docker
docker compose up worker
```

## Celery Beat

```bash
celery -A config beat --loglevel=info
# Docker
docker compose up beat
```

## Flower (Celery monitoring)

```bash
celery -A config flower --port=5555
# Docker
docker compose up flower
# → http://localhost:5555/
```

---

## Testing

Tests use **pytest** with **pytest-django** and **SQLite** by default.

```bash
# Run the full suite
pytest

# Run a single section
pytest tests/test_section1_orders.py -v
pytest tests/test_section2_email_queue.py -v
pytest tests/test_section3_tenants.py -v

# With coverage
pytest --cov=orders --cov=email_queue --cov=tenants --cov-report=term-missing
```

> **Note:** Rate-limiter tests require a live Redis instance. They are
> automatically skipped when Redis is unavailable. To run them, start Redis
> first (`docker run -d -p 6379:6379 redis:7-alpine`).

---

## django-silk Profiler

django-silk is integrated and available at:

```
http://localhost:8000/silk/
```

### Demonstrating the N+1 problem

1. Seed data: `python manage.py seed_orders --customers=20 --orders=100 --items=5 --clear`
2. Hit the slow endpoint: `curl http://localhost:8000/api/orders/summary/`
3. Open `http://localhost:8000/silk/` → click the request → **SQL Queries** tab.
   You'll see **hundreds** of queries.
4. Hit the fast endpoint: `curl http://localhost:8000/api/orders/summary/optimized/`
5. Compare — the fast version shows only **3** queries.

See [`SECTION1/incident_log.md`](SECTION1/incident_log.md) for the full
investigation write-up.

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/orders/summary/` | Order summary (slow, N+1) |
| GET | `/api/orders/summary/optimized/` | Order summary (optimised) |
| POST | `/api/email/submit/` | Submit an email job |
| GET | `/api/email/status/<id>/` | Email job status |
| GET | `/api/email/stats/` | Aggregate job counts |
| GET | `/api/tenants/orders/` | Tenant-scoped orders (requires `X-Tenant-ID`) |
| GET | `/silk/` | django-silk profiler UI |
| GET | `/admin/` | Django admin |

---

## Management Commands

| Command | Description |
|---------|-------------|
| `seed_orders` | Seed demo customers/products/orders for the N+1 demo |
| `seed_emails --count=500` | Submit 500 email jobs to demonstrate the rate limiter |

---

## License

This project is an assessment submission.
