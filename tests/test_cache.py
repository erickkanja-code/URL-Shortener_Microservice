"""Tests for redirect caching (cache-aside) and cache invalidation."""

import json
from datetime import datetime, timedelta, timezone

import redis

from app.core import cache
from app.core.config import REDIRECT_CACHE_TTL_SECONDS
from app.services.url import redirect_cache_key
from tests.helpers import create_url, url_detail


def visit(client, short_code):
    """Visit a short link without following the redirect."""
    return client.get(f"/{short_code}/", follow_redirects=False)


def selects_from_urls(statements):
    """Return the SQL statements that read the urls table."""
    return [sql for sql in statements if sql.lstrip().upper().startswith("SELECT") and "FROM urls" in sql]


# ---------- Cache-aside ----------

def test_first_visit_caches_the_redirect(client, fake_redis, user_headers):
    created = create_url(client, user_headers, "https://example.com/page")
    key = redirect_cache_key(created["short_code"])
    assert fake_redis.get(key) is None

    visit(client, created["short_code"])

    cached = json.loads(fake_redis.get(key))
    assert cached["original_url"] == "https://example.com/page"
    assert 0 < fake_redis.ttl(key) <= REDIRECT_CACHE_TTL_SECONDS


def test_cached_redirect_does_not_query_the_url(client, user_headers, query_counter):
    created = create_url(client, user_headers)
    visit(client, created["short_code"])  # miss: reads the database and fills the cache
    query_counter.clear()

    response = visit(client, created["short_code"])  # hit

    assert response.status_code == 302
    assert selects_from_urls(query_counter) == []


def test_unknown_codes_are_not_cached(client, fake_redis):
    assert visit(client, "unknown").status_code == 404
    assert fake_redis.keys("redirect:*") == []


def test_cache_never_outlives_the_urls_expiry(client, fake_redis, user_headers):
    in_ten_minutes = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    created = create_url(client, user_headers, expires_at=in_ten_minutes)

    visit(client, created["short_code"])

    assert fake_redis.ttl(redirect_cache_key(created["short_code"])) <= 600


def test_cached_visits_are_still_counted(client, user_headers):
    created = create_url(client, user_headers)

    for _ in range(3):
        visit(client, created["short_code"])

    body = client.get(url_detail(created["short_code"]), headers=user_headers).json()
    assert body["click_count"] == 3


# ---------- Invalidation ----------

def test_updating_a_url_clears_its_cached_redirect(client, fake_redis, user_headers):
    created = create_url(client, user_headers, "https://old.com")
    visit(client, created["short_code"])

    client.put(url_detail(created["short_code"]), json={"original_url": "https://new.com"}, headers=user_headers)

    assert fake_redis.get(redirect_cache_key(created["short_code"])) is None
    assert visit(client, created["short_code"]).headers["location"] == "https://new.com/"


def test_deleting_a_url_stops_cached_redirects(client, user_headers):
    created = create_url(client, user_headers)
    visit(client, created["short_code"])

    client.delete(url_detail(created["short_code"]), headers=user_headers)

    assert visit(client, created["short_code"]).status_code == 404


# ---------- Redis failures ----------

class BrokenRedis:
    """Stands in for a Redis server that is down: every command fails."""

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise redis.ConnectionError("Redis is down")

        return fail


def test_redirect_still_works_when_redis_is_down(client, user_headers, monkeypatch):
    created = create_url(client, user_headers, "https://example.com/page")
    monkeypatch.setattr(cache, "redis_client", BrokenRedis())

    response = visit(client, created["short_code"])

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/page"


def test_updates_still_work_when_redis_is_down(client, user_headers, monkeypatch):
    created = create_url(client, user_headers)
    monkeypatch.setattr(cache, "redis_client", BrokenRedis())

    response = client.put(url_detail(created["short_code"]), json={"title": "New"}, headers=user_headers)

    assert response.status_code == 200