# URL Shortener Microservice

[![CI](https://github.com/erickkanja-code/URL-Shortener_Microservice/actions/workflows/ci.yml/badge.svg)](https://github.com/erickkanja-code/URL-Shortener_Microservice/actions/workflows/ci.yml)

A URL shortener built with FastAPI, PostgreSQL, Redis and Celery. Users log in with JWT, shorten and tag URLs, and view click analytics. Redirects are cached in Redis, clicks are saved by background workers, and expired links are archived nightly.

## Tech Stack

FastAPI · Gunicorn + Uvicorn workers · PostgreSQL 17 · SQLAlchemy 2 + Alembic · Redis 7 · Celery 5 + Beat · PyJWT · Argon2 · SlowAPI · Docker Compose · pytest · Ruff · GitHub Actions

## Architecture

```mermaid
flowchart LR
    Client --> API["api<br/>Gunicorn + Uvicorn"]
    API --> DB[("PostgreSQL")]
    API -->|"cache, rate limits, task queue"| Redis[("Redis")]
    Beat["beat<br/>nightly schedule"] --> Redis
    Redis --> Worker["worker<br/>Celery"]
    Worker --> DB
    Migrate["migrate<br/>runs once"] --> DB
```

Code is layered: `api/` (HTTP) → `services/` (business rules) → `managers/` (reusable queries) → `models/`, with `schemas/` as the API contract, `tasks/` for Celery tasks and `core/` for infrastructure.

## Setup

### Prerequisites

- Docker Desktop
- [uv](https://docs.astral.sh/uv/) (only to run tests or the app outside Docker)

### 1. Clone and configure

```bash
git clone https://github.com/erickkanja-code/URL-Shortener_Microservice.git
cd URL-Shortener_Microservice
cp .env.example .env
```

In `.env`, set your own `POSTGRES_PASSWORD` (and the same password in `DATABASE_URL` and `TEST_DATABASE_URL`), and a real `JWT_SECRET_KEY`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

| Variable | Purpose |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Database credentials, used when the database is first created |
| `DATABASE_URL` | Database URL for running outside Docker (`localhost:5433`) |
| `TEST_DATABASE_URL` | Separate database for tests, emptied after each test |
| `JWT_SECRET_KEY` | Signs tokens. Keep it secret and never commit it |

Optional, with defaults: `REDIS_URL`, `CELERY_BROKER_URL`, `RATE_LIMIT_STORAGE_URI`, `REDIRECT_CACHE_TTL_SECONDS` (3600), `ACCESS_TOKEN_EXPIRE_MINUTES` (15), `REFRESH_TOKEN_EXPIRE_DAYS` (7), `LOG_LEVEL` (INFO), `WEB_CONCURRENCY` (2).

### 2. Start everything

```bash
docker compose up --build -d
```

This applies the migrations (creating the tables and default tags), then starts the API, a Celery worker, Celery Beat, PostgreSQL and Redis.

### 3. Check it is running

```bash
docker compose ps                      # migrate: Exited (0); api: healthy; others: running
curl http://localhost:8000/health      # {"status":"ok","database":"ok","redis":"ok"}
```

On Windows PowerShell, use `curl.exe`.

### 4. Use the API

1. Open [localhost:8000/docs](http://localhost:8000/docs).
2. Register with `POST /api/v1/auth/register/`, then log in with `POST /api/v1/auth/login/`.
3. Click **Authorize** and paste the `access_token`.

New accounts are Free. To try Premium features:

```bash
docker compose exec db psql -U <POSTGRES_USER> -d <POSTGRES_DB> -c "UPDATE users SET tier = 'Premium', is_premium = true WHERE email = 'you@example.com';"
```

### 5. Run the tests

```bash
uv sync
docker compose exec db createdb -U <POSTGRES_USER> url_shortener_test   # once
uv run pytest                                                           # 182 tests
uv run ruff check app tests gunicorn.conf.py
```

Tests use a real PostgreSQL database, an in-memory fake Redis, and run Celery tasks inline, so no worker is needed.

### Running outside Docker (optional)

```bash
docker compose up -d db redis
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
uv run celery -A app.core.celery_app:celery_app worker --pool=solo   # second terminal
uv run celery -A app.core.celery_app:celery_app beat                 # third terminal
```

`compose.yaml` does not publish Redis's port, so add `ports: ["6379:6379"]` to the `redis` service for this.

### Useful commands

| Command | What it does |
|---|---|
| `docker compose logs -f api worker beat` | Follow the logs |
| `docker compose exec worker celery -A app.core.celery_app:celery_app call app.tasks.maintenance.archive_expired_urls_task` | Run the archive job now |
| `docker compose down` | Stop, keeping data |
| `docker compose down -v` | Stop and **delete all data** |

Rebuild with `--build` after changing code, dependencies or migrations.

### Continuous integration

Every push to `master` runs Ruff, `alembic check` and the tests, then starts the full Compose stack and waits for `/health` to return 200.

## API

Interactive docs at `/docs`. Authenticated endpoints need `Authorization: Bearer <access token>`.

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `POST` | `/api/v1/auth/register/` | — | Create an account |
| `POST` | `/api/v1/auth/login/` | — | Get access and refresh tokens (5 attempts/min) |
| `POST` | `/api/v1/auth/refresh/` | — | Get a new access token |
| `POST` | `/api/v1/urls/` | ✓ | Shorten a URL |
| `GET` | `/api/v1/urls/` | ✓ | List your URLs: `page`, `size`, `tag`, `status` (all/active/expired), `sort` (newest/popular) |
| `GET` | `/api/v1/urls/{code}/` | ✓ | URL details (any user) |
| `PUT` | `/api/v1/urls/{code}/` | owner | Update a URL |
| `DELETE` | `/api/v1/urls/{code}/` | owner | Deactivate a URL (history kept) |
| `GET` | `/api/v1/analytics/{code}/` | owner, Premium | Clicks per day and per country |
| `GET` | `/health` | — | Database and Redis status (200 or 503) |
| `GET` | `/{code}/` | — | Redirect (302) and record the click |

| Feature | Free | Premium |
|---|---|---|
| Active URLs | 10 | Unlimited |
| Custom aliases | ❌ | ✅ |
| Analytics | ❌ | ✅ |

Errors use `{"detail": "..."}`: `400` unknown tags · `401` bad credentials or token · `403` not owner or tier limit · `404` not found · `409` duplicate · `410` deleted or archived · `422` invalid input · `429` rate limited · `503` dependency down.

## How It Works

- **Caching:** redirects use cache-aside. Redis is checked first; on a miss the URL is read from PostgreSQL and cached for up to an hour (never past its expiry). Updates, deletes and archiving remove the cache key. If Redis is down, redirects fall back to the database.
- **Background clicks:** the redirect calls `track_click_task.delay(...)` and returns immediately. A worker looks up the visitor's location and saves the click. Tasks retry on database errors, and clicks are saved directly if the queue is down.
- **Nightly archiving:** Celery Beat runs a job at 02:00 UTC that deactivates expired URLs and sets `archived_at`. It is safe to run repeatedly.
- **Logging:** every process logs JSON to stdout. Each request is logged with status and duration; unhandled errors are logged with tracebacks and return a generic 500; failed logins, 401/403/429 responses and unsafe URLs are logged as security warnings. Passwords and tokens are never logged.
- **Health:** `/health` runs `SELECT 1` and a Redis `PING`; Docker uses it as the API's health check.

## Design Decisions

- **Short codes:** 7 random characters from `secrets`, checked before insert and protected by a unique constraint, so a race returns 409, not 500.
- **Security:** Argon2 password hashes, 15-minute access tokens, identical errors for unknown email and wrong password, login rate limit shared through Redis, and URL sanitization (http/https only, no credentials, localhost or private IPs).
- **Queries:** indexes on `short_code`, `created_at` and both foreign keys; N+1 avoided with eager loading; analytics computed with SQL `GROUP BY`; click counts incremented atomically in SQL.
- **Deletion is soft:** deleted and archived URLs keep their history but cannot be changed.
- **Production setup:** Gunicorn supervises workers, migrations run in a one-off container, services restart on failure, the image runs as a non-root user, and `.dockerignore` keeps secrets out of the image.
- **Geolocation** uses ip-api.com's free plan with a 2-second timeout; failures store the location as unknown.

## Roadmap

| Module | Focus | Status |
|---|---|---|
| 5–7 | Architecture, data models, authentication, rate limiting | Done |
| 8 | Caching, Celery, scheduling, logging, health check, Gunicorn | Done |
| 9 | URL preview service | Planned |