"""Click tracking, done in the background (write-behind).

The redirect never writes clicks itself. It calls `track_click`, which puts
a `track_click_task` on the queue and returns immediately; a worker then
looks up the visitor's location and saves the click.
"""

import logging

from kombu.exceptions import OperationalError as BrokerUnavailable
from sqlalchemy.exc import OperationalError as DatabaseUnavailable

from app.core.celery_app import celery_app
from app.core.database import SessionLocal
from app.services.url import record_click

logger = logging.getLogger(__name__)


@celery_app.task(
    autoretry_for=(DatabaseUnavailable,),
    retry_backoff=True,
    max_retries=5,
)
def track_click_task(
    url_id: int,
    ip_address: str,
    user_agent: str,
    referrer: str | None = None,
) -> None:
    """Save one click, in a worker process.

    If the database is unreachable, the task is retried up to 5 times,
    waiting longer each time (1s, 2s, 4s, ...), before giving up.
    """
    with SessionLocal() as db:
        record_click(db, url_id, ip_address, user_agent, referrer)


def track_click(
    url_id: int,
    ip_address: str,
    user_agent: str,
    referrer: str | None = None,
) -> None:
    """Queue a click to be saved in the background.

    If the queue itself (Redis) is unreachable, the click is saved right
    away instead, so no click is ever lost: the redirect is slower, but
    still works.
    """
    try:
        track_click_task.delay(url_id, ip_address, user_agent, referrer)
    except BrokerUnavailable:
        logger.warning("click queue unavailable, saving click directly", extra={"url_id": url_id})
        with SessionLocal() as db:
            record_click(db, url_id, ip_address, user_agent, referrer)