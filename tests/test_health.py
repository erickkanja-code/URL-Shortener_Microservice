"""Tests for GET /health."""

import logging

import pytest
import redis
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core import cache
from app.core.database import get_db
from app.main import app

HEALTH_ENDPOINT = "/health"

# Nothing listens on port 1. 127.0.0.1 (not "localhost") means one connection
# attempt instead of two (IPv6 and IPv4), and the timeout stops a slow
# operating system or firewall from holding the test for long.
UNREACHABLE_DATABASE_URL = "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none"


@pytest.fixture
def database_down(client):
    """Make the app's requests use a database that can't be reached."""
    engine = create_engine(UNREACHABLE_DATABASE_URL, connect_args={"connect_timeout": 2})

    def unreachable_db():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = unreachable_db
    yield
    engine.dispose()


@pytest.fixture
def redis_down(monkeypatch):
    """Point the app's Redis client at a server that can't be reached."""
    unreachable = redis.Redis(host="127.0.0.1", port=1, socket_connect_timeout=1)
    monkeypatch.setattr(cache, "redis_client", unreachable)


def test_healthy_when_database_and_redis_are_up(client):
    response = client.get(HEALTH_ENDPOINT)

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "redis": "ok"}


def test_needs_no_login(client):
    assert client.get(HEALTH_ENDPOINT).status_code != 401


def test_unhealthy_when_database_is_down(client, database_down, caplog):
    response = client.get(HEALTH_ENDPOINT)

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "unavailable", "redis": "ok"}
    [record] = [r for r in caplog.records if r.getMessage() == "health check failed"]
    assert record.levelno == logging.ERROR
    assert record.component == "database"


def test_unhealthy_when_redis_is_down(client, redis_down, caplog):
    response = client.get(HEALTH_ENDPOINT)

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "ok", "redis": "unavailable"}
    [record] = [r for r in caplog.records if r.getMessage() == "health check failed"]
    assert record.component == "redis"


def test_reports_each_dependency_when_both_are_down(client, database_down, redis_down):
    response = client.get(HEALTH_ENDPOINT)

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "database": "unavailable",
        "redis": "unavailable",
    }


def test_failure_details_are_not_sent_to_the_client(client, database_down):
    body = client.get(HEALTH_ENDPOINT).text

    assert "127.0.0.1:1" not in body
    assert "nobody" not in body