"""Tests for the nightly job that archives expired URLs, and its schedule."""

from datetime import datetime, timedelta, timezone

from celery.schedules import crontab
from sqlalchemy import select

from app.core.celery_app import celery_app
from app.models import URL
from app.services.url import archive_expired_urls, redirect_cache_key
from app.tasks.maintenance import archive_expired_urls_task
from tests.helpers import url_detail

NOW = datetime.now(timezone.utc)


def add_url(db_session, owner, short_code, **fields) -> URL:
    """Insert a URL directly, so it can be given a past expiry date."""
    url = URL(
        original_url=f"https://example.com/{short_code}",
        short_code=short_code,
        owner_id=owner.id,
        **fields,
    )
    db_session.add(url)
    db_session.commit()
    return url


def by_code(db_session, short_code) -> URL:
    return db_session.scalars(select(URL).where(URL.short_code == short_code)).one()


# ---------- What gets archived ----------

def test_archives_only_expired_active_urls(db_session, user):
    add_url(db_session, user, "expired", expires_at=NOW - timedelta(days=1))
    add_url(db_session, user, "future", expires_at=NOW + timedelta(days=1))
    add_url(db_session, user, "forever")
    add_url(db_session, user, "deleted", expires_at=NOW - timedelta(days=1), is_active=False)

    archived = archive_expired_urls(db_session)

    assert archived == 1
    expired = by_code(db_session, "expired")
    assert expired.is_active is False
    assert expired.archived_at is not None
    assert by_code(db_session, "future").archived_at is None
    assert by_code(db_session, "forever").archived_at is None
    assert by_code(db_session, "deleted").archived_at is None  # deleted by its owner, not archived


def test_running_twice_archives_nothing_the_second_time(db_session, user):
    add_url(db_session, user, "expired", expires_at=NOW - timedelta(days=1))

    assert archive_expired_urls(db_session) == 1
    assert archive_expired_urls(db_session) == 0


def test_archiving_clears_cached_redirects(db_session, user, fake_redis):
    add_url(db_session, user, "expired", expires_at=NOW - timedelta(days=1))
    fake_redis.set(redirect_cache_key("expired"), '{"url_id": 1, "original_url": "x"}')

    archive_expired_urls(db_session)

    assert fake_redis.get(redirect_cache_key("expired")) is None


# ---------- Archived URLs are read-only ----------

def test_archived_url_can_be_read_but_not_changed(client, db_session, user, user_headers):
    add_url(db_session, user, "expired", expires_at=NOW - timedelta(days=1))
    archive_expired_urls(db_session)

    read = client.get(url_detail("expired"), headers=user_headers)
    update = client.put(url_detail("expired"), json={"expires_at": None}, headers=user_headers)
    delete = client.delete(url_detail("expired"), headers=user_headers)

    assert read.status_code == 200
    assert read.json()["archived_at"] is not None
    assert update.status_code == 410
    assert update.json()["detail"] == "This URL expired and has been archived"
    assert delete.status_code == 410


# ---------- The task and its schedule ----------

def test_task_archives_and_returns_the_count(client, db_session, user):
    add_url(db_session, user, "expired", expires_at=NOW - timedelta(days=1))

    assert archive_expired_urls_task.delay().get() == 1  # eager mode runs it right away


def test_archive_task_is_scheduled_nightly_at_two_utc():
    entry = celery_app.conf.beat_schedule["archive-expired-urls-nightly"]

    assert entry["task"] == archive_expired_urls_task.name
    assert entry["schedule"] == crontab(hour=2, minute=0)
    assert celery_app.conf.timezone == "UTC"