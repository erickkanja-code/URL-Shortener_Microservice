"""Health checks: can the app reach the services it depends on?"""

import logging

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core import cache
from app.schemas.health import HealthResponse, HealthStatus

logger = logging.getLogger(__name__)


def database_is_up(db: Session) -> bool:
    """Return True if PostgreSQL answers a trivial query."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.error("health check failed", extra={"component": "database"}, exc_info=True)
        return False
    return True


def redis_is_up() -> bool:
    """Return True if Redis answers a PING."""
    if cache.ping():
        return True
    logger.error("health check failed", extra={"component": "redis"})
    return False


def check_health(db: Session) -> HealthResponse:
    """Check every dependency. The app is healthy only if all of them are up."""
    database_ok = database_is_up(db)
    redis_ok = redis_is_up()

    def status(ok: bool) -> HealthStatus:
        return HealthStatus.OK if ok else HealthStatus.UNAVAILABLE

    return HealthResponse(
        status=status(database_ok and redis_ok),
        database=status(database_ok),
        redis=status(redis_ok),
    )