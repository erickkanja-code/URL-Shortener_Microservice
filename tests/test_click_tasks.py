"""Tests for write-behind click tracking with Celery.

Most tests run tasks inline (eager mode, set up by the `client` fixture).
The tests here switch eager mode off where needed, to prove the redirect
queues the click instead of saving it.
"""

from contextlib import nullcontext

from kombu.exceptions import OperationalError
from sqlalchemy import select

from app.core.celery_app import celery_app
from app.models import URL, Click
from app.tasks import clicks
from app.tasks.clicks import track_click_task
from tests.helpers import create_url


def visit(client, short_code, **headers):
    """Visit a short link without following the redirect."""
    return client.get(f"/{short_code}/", headers=headers, follow_redirects=False)


def test_redirect_queues_the_click_instead_of_saving_it(client, db_session, user_headers, monkeypatch):
    created = create_url(client, user_headers)
    url_id = db_session.scalars(select(URL.id)).one()
    queued = []
    monkeypatch.setattr(track_click_task, "delay", lambda *args: queued.append(args))

    response = visit(client, created["short_code"], **{"user-agent": "TestBrowser"})

    assert response.status_code == 302
    assert queued == [(url_id, "0.0.0.0", "TestBrowser", None)]
    assert db_session.scalars(select(Click)).all() == []  # nothing written by the request


def test_click_task_saves_the_click_and_counts_it(db_session, user, monkeypatch):
    url = URL(original_url="https://example.com", short_code="abc", owner_id=user.id)
    db_session.add(url)
    db_session.commit()
    monkeypatch.setattr(clicks, "SessionLocal", lambda: nullcontext(db_session))

    track_click_task(url.id, "8.8.4.4", "TestBrowser", "https://google.com")

    click = db_session.scalars(select(Click)).one()
    assert click.user_agent == "TestBrowser"
    assert click.referrer == "https://google.com"
    db_session.refresh(url)
    assert url.click_count == 1


def test_clicks_are_saved_directly_when_the_queue_is_down(client, db_session, user_headers, monkeypatch):
    created = create_url(client, user_headers)

    def queue_down(*args):
        raise OperationalError("Redis is down")

    monkeypatch.setattr(celery_app.conf, "task_always_eager", False)
    monkeypatch.setattr(track_click_task, "delay", queue_down)

    response = visit(client, created["short_code"])

    assert response.status_code == 302
    assert len(db_session.scalars(select(Click)).all()) == 1


def test_click_task_is_retried_when_the_database_is_down():
    assert track_click_task.max_retries == 5
    assert track_click_task.autoretry_for  # retries on database connection errors