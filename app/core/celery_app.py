"""The Celery application: runs background tasks in separate worker processes.

Start a worker with:
    celery -A app.core.celery_app:celery_app worker --loglevel=info

Start the scheduler (exactly one, for periodic tasks) with:
    celery -A app.core.celery_app:celery_app beat --loglevel=info

The API sends tasks with `.delay(...)`, which only puts a message on the
Redis queue. A worker takes it off the queue and runs it, so the API can
answer its request without waiting for the work to finish.
"""

from celery import Celery
from celery.schedules import crontab
from celery.signals import setup_logging, worker_process_init

from app.core.config import CELERY_BROKER_URL
from app.core.database import engine
from app.core.logging import configure_logging

celery_app = Celery(
    "url_shortener",
    broker=CELERY_BROKER_URL,
    include=["app.tasks.clicks", "app.tasks.maintenance"],
)

celery_app.conf.update(
    # Tasks travel as JSON, so their arguments must be plain data (ids, strings).
    task_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    # Nothing waits for a task's return value, so don't store results.
    task_ignore_result=True,
    # Acknowledge a task only after it finishes: if a worker crashes halfway,
    # the task goes back on the queue instead of being lost.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    # Take one task at a time, so tasks aren't held by a busy worker.
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
)

# Periodic tasks, sent to the queue by Celery Beat. Times are UTC.
celery_app.conf.beat_schedule = {
    "archive-expired-urls-nightly": {
        "task": "app.tasks.maintenance.archive_expired_urls_task",
        "schedule": crontab(hour=2, minute=0),  # every day at 02:00 UTC
    },
}


@setup_logging.connect
def use_json_logging(**kwargs) -> None:
    """Make the worker and Beat log JSON, like the API.

    Connecting to this signal tells Celery not to set up its own text
    logging, so our configuration is the only one.
    """
    configure_logging()


@worker_process_init.connect
def reset_database_pool(**kwargs) -> None:
    """Give each worker process its own database connections.

    Celery starts worker processes by copying (forking) the main one. Database
    connections must never be shared between processes, so each new process
    discards the copied pool and opens fresh connections when it needs them.
    """
    engine.dispose(close=False)