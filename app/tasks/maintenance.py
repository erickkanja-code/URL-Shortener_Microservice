"""Scheduled maintenance tasks, sent by Celery Beat."""

import logging

from app.core.celery_app import celery_app
from app.core.database import SessionLocal
from app.services.url import archive_expired_urls

logger = logging.getLogger(__name__)


@celery_app.task
def archive_expired_urls_task() -> int:
    """Archive every URL that has expired. Scheduled nightly at 02:00 UTC.

    Safe to run more than once: URLs that are already archived (or deleted)
    are skipped, so a repeated run simply archives nothing.
    """
    with SessionLocal() as db:
        archived = archive_expired_urls(db)
    logger.info("archived expired URLs", extra={"archived_count": archived})
    return archived