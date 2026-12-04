"""Shared fixtures for the test suite.

The tests run against a real PostgreSQL database, set by TEST_DATABASE_URL,
because the app relies on Postgres features such as INET columns,
timezone-aware timestamps and CAST to DATE. That database must be separate
from the development one: every table in it is emptied after each test.

Lifecycle:
- once per test run: drop and recreate all tables from the models
- before each test: seed the default tags, reset the rate limiter, and
  swap Redis for an empty in-memory fake
- Celery tasks run immediately, in the test process ("eager" mode), using
  the test's database session, so no broker or worker is needed
- after each test: empty every table, so tests never affect each other
"""

import os
from contextlib import nullcontext

import fakeredis
import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from app.core import cache
from app.core.celery_app import celery_app
from app.core.database import get_db
from app.core.rate_limit import limiter
from app.core.security import hash_password
from app.main import app
from app.models import Base, Tag, Tier, User
from app.tasks import clicks, maintenance
from tests.helpers import TEST_PASSWORD, auth_headers

load_dotenv()

TEST_DATABASE_URL = os.environ["TEST_DATABASE_URL"]
DEFAULT_TAGS = ["Marketing", "Social", "Personal", "Work", "News"]

if TEST_DATABASE_URL == os.environ.get("DATABASE_URL"):
    raise RuntimeError(
        "TEST_DATABASE_URL must point to a separate database: the tests delete all data in it."
    )


@pytest.fixture(scope="session")
def engine():
    """Create the test engine and fresh tables, once for the whole test run."""
    engine = create_engine(TEST_DATABASE_URL)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(engine):
    """Give a test a database session with the default tags already seeded.

    After the test, every table is emptied and the id counters are reset.
    """
    with Session(engine) as session:
        session.add_all([Tag(name=name) for name in DEFAULT_TAGS])
        session.commit()
        yield session

    with engine.begin() as connection:
        connection.execute(
            text("TRUNCATE users, urls, clicks, tags, url_tags RESTART IDENTITY CASCADE")
        )


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    """Clear the rate limiter's counters before every test.

    The counters live in memory and would otherwise carry over between
    tests, so login attempts in one test could get another test rate-limited.
    """
    limiter.reset()


@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    """Replace the Redis client with an empty in-memory fake for every test.

    The tests need no Redis server, and nothing cached in one test can
    leak into another.
    """
    fake = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(cache, "redis_client", fake)
    return fake


@pytest.fixture
def run_tasks_inline(db_session, monkeypatch):
    """Run Celery tasks immediately, in the test, against the test database.

    Eager mode makes `.delay(...)` run the task right away instead of queuing
    it. Tasks open their own session with SessionLocal; here that returns the
    test's session instead (left open by `nullcontext`), so tasks write to the
    test database and the test sees their changes straight away.
    """
    eager_settings = {"task_always_eager": True, "task_eager_propagates": True}
    previous_settings = {key: celery_app.conf.get(key) for key in eager_settings}
    celery_app.conf.update(eager_settings)
    monkeypatch.setattr(clicks, "SessionLocal", lambda: nullcontext(db_session))
    monkeypatch.setattr(maintenance, "SessionLocal", lambda: nullcontext(db_session))

    yield

    celery_app.conf.update(previous_settings)


@pytest.fixture
def client(db_session, run_tasks_inline):
    """Give a test an HTTP client for the app, wired to the test database.

    `dependency_overrides` makes every endpoint receive the test's session
    instead of a session on the development database. Background tasks run
    inline (see `run_tasks_inline`).
    """

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def user(db_session) -> User:
    """A Free-tier user who owns URLs in the tests."""
    user = User(email="free@example.com", hashed_password=hash_password(TEST_PASSWORD))
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture
def other_user(db_session) -> User:
    """A second user, on the Premium tier.

    Used for ownership checks (a different user from `user`) and for
    Premium-only features.
    """
    user = User(
        email="premium@example.com",
        hashed_password=hash_password(TEST_PASSWORD),
        is_premium=True,
        tier=Tier.PREMIUM,
    )
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture
def user_headers(user) -> dict:
    """Request headers that authenticate as `user`."""
    return auth_headers(user)


@pytest.fixture
def other_user_headers(other_user) -> dict:
    """Request headers that authenticate as `other_user`."""
    return auth_headers(other_user)


@pytest.fixture
def query_counter(engine):
    """Record every SQL statement sent to the database during a test.

    The test receives a list; each statement is appended as it runs, so
    `len(query_counter)` is the number of queries executed.
    """
    statements = []

    def record(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    yield statements
    event.remove(engine, "before_cursor_execute", record)