"""Redis cache.

Redis is an optimization, never the source of truth: PostgreSQL always
holds the real data. So every function here treats Redis as optional. If
Redis is down or slow, reads behave like a cache miss and writes are
skipped, and the app keeps working from the database, only slower.
"""

import json
import logging

import redis

from app.core.config import REDIS_URL

logger = logging.getLogger(__name__)

# One client for the whole app. It holds a connection pool and only connects
# when first used. Short timeouts stop a struggling Redis from slowing down
# every request that touches the cache.
redis_client = redis.Redis.from_url(
    REDIS_URL,
    decode_responses=True,
    socket_connect_timeout=1,
    socket_timeout=1,
)


def cache_get(key: str) -> dict | None:
    """Return the JSON value stored at `key`, or None if missing or Redis fails."""
    try:
        value = redis_client.get(key)
    except redis.RedisError:
        logger.warning("cache read failed", extra={"cache_key": key})
        return None
    return json.loads(value) if value is not None else None


def cache_set(key: str, value: dict, ttl_seconds: int) -> None:
    """Store `value` as JSON at `key`, expiring after `ttl_seconds`."""
    try:
        redis_client.set(key, json.dumps(value), ex=ttl_seconds)
    except redis.RedisError:
        logger.warning("cache write failed", extra={"cache_key": key})


def cache_delete(key: str) -> None:
    """Delete `key`, so the next read is a miss and fetches fresh data."""
    try:
        redis_client.delete(key)
    except redis.RedisError:
        logger.warning("cache delete failed", extra={"cache_key": key})


def ping() -> bool:
    """Return True if Redis answers. Used by the health endpoint."""
    try:
        return bool(redis_client.ping())
    except redis.RedisError:
        return False