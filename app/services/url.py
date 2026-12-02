"""Business logic for short URLs.

These functions hold the rules of the app (duplicates are rejected, an
alias becomes the short code, deleting means deactivating, and so on).
They know nothing about URL paths or request objects; the API layer calls
them with plain values and the logged-in user.

Permissions follow the IsOwnerOrReadOnly rule: any logged-in user may read
a URL's details, but only its owner may change or deactivate it. Tier rules
(the active URL limit and custom aliases) come from `app.services.tiers`.

They raise `HTTPException` directly. This is a deliberate simplification:
a stricter design would raise custom exceptions and let the API layer turn
them into HTTP responses.
"""

import secrets
import string
from datetime import datetime, timezone
from typing import NamedTuple

from fastapi import HTTPException
from sqlalchemy import exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.cache import cache_delete, cache_get, cache_set
from app.core.config import REDIRECT_CACHE_TTL_SECONDS
from app.core.geolocation import lookup_location
from app.managers.url import URLManager
from app.models import URL, Click, Tag, User
from app.schemas.url import URLCreate, URLSort, URLStatus, URLUpdate
from app.services.tiers import ensure_can_use_custom_alias, ensure_within_active_url_limit

ALPHABET = string.ascii_letters + string.digits
SHORT_CODE_LENGTH = 7
MAX_SHORT_CODE_ATTEMPTS = 10


def random_short_code() -> str:
    """Return a random 7-character code from ALPHABET, without checking whether it is taken."""
    return "".join(secrets.choice(ALPHABET) for _ in range(SHORT_CODE_LENGTH))


def short_code_taken(db: Session, short_code: str) -> bool:
    """Return True if any URL already uses this short code (random or custom alias)."""
    return db.scalar(select(exists().where(URL.short_code == short_code)))


def generate_short_code(db: Session) -> str:
    """Return a random short code that no URL is using yet.

    Tries up to MAX_SHORT_CODE_ATTEMPTS codes. With 62^7 (about 3.5 trillion)
    possible codes a collision is very rare, but the limit guarantees the
    loop always ends. Raises 503 if every attempt was taken.
    """
    for _ in range(MAX_SHORT_CODE_ATTEMPTS):
        short_code = random_short_code()
        if not short_code_taken(db, short_code):
            return short_code
    raise HTTPException(
        status_code=503, detail="Could not generate a unique short code. Please try again."
    )


def get_tags(db: Session, names: list[str]) -> list[Tag]:
    """Return the Tag rows for the given names.

    Raises 400 if any name does not match an existing tag.
    """
    if not names:
        return []
    tags = db.scalars(select(Tag).where(Tag.name.in_(names))).all()
    missing = set(names) - {tag.name for tag in tags}
    if missing:
        raise HTTPException(status_code=400, detail=f"Unknown tags: {', '.join(sorted(missing))}")
    return list(tags)


def get_url(db: Session, short_code: str) -> URL:
    """Return the URL with this short code, with its owner and tags loaded.

    Any logged-in user may read any URL (the "ReadOnly" part of
    IsOwnerOrReadOnly). Raises 404 if the short code does not exist.
    """
    query = URLManager.with_owner_and_tags(select(URL).where(URL.short_code == short_code))
    url = db.scalar(query)
    if url is None:
        raise HTTPException(status_code=404, detail="URL not found")
    return url


def ensure_owner(url: URL, user: User) -> None:
    """Raise 403 unless the user owns the URL (the "IsOwner" part of IsOwnerOrReadOnly)."""
    if url.owner_id != user.id:
        raise HTTPException(status_code=403, detail="You do not own this URL")


def ensure_not_deleted(url: URL) -> None:
    """Raise 410 if the URL has been deleted or archived.

    Deleted and archived URLs keep their details and click history, which
    can still be read, but they can no longer be changed or deleted again.
    """
    if url.archived_at is not None:
        raise HTTPException(status_code=410, detail="This URL expired and has been archived")
    if not url.is_active:
        raise HTTPException(status_code=410, detail="This URL has been deleted")


def ensure_not_already_shortened(
    db: Session, owner: User, original_url: str, ignore_url_id: int | None = None
) -> None:
    """Raise 409 if the owner already has a short URL for `original_url`.

    `ignore_url_id` skips one URL, so an update can keep its own address.
    """
    query = select(URL.id).where(URL.original_url == original_url, URL.owner_id == owner.id)
    if ignore_url_id is not None:
        query = query.where(URL.id != ignore_url_id)
    if db.scalar(select(exists(query))):
        raise HTTPException(status_code=409, detail="This URL has already been shortened")


def create_url(db: Session, payload: URLCreate, owner: User) -> URL:
    """Create and save a short URL owned by the given user.

    Raises 409 if this owner already shortened this URL or the alias is
    taken, 400 for unknown tags, and 403 if a Free user asks for a custom
    alias or would go over the active URL limit. A custom alias, when
    given, becomes the short code.

    Duplicate short codes are prevented twice: the code is checked before
    saving, and if another request takes the same code in the moment
    between that check and the insert, the database's unique constraint
    rejects the insert and the client gets a 409 instead of a server error.
    """
    original_url = str(payload.original_url)
    ensure_not_already_shortened(db, owner, original_url)

    if payload.custom_alias:
        ensure_can_use_custom_alias(owner)
        if short_code_taken(db, payload.custom_alias):
            raise HTTPException(status_code=409, detail="This alias is already taken")
        short_code = payload.custom_alias
    else:
        short_code = generate_short_code(db)

    new_url = URL(
        original_url=original_url,
        short_code=short_code,
        custom_alias=payload.custom_alias,
        owner_id=owner.id,
        title=payload.title,
        description=payload.description,
        expires_at=payload.expires_at,
        tags=get_tags(db, payload.tags),
    )
    db.add(new_url)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="This short code was just taken. Please try again."
        )
    ensure_within_active_url_limit(db, owner)
    db.commit()
    return new_url


def list_urls(
    db: Session,
    owner: User,
    page: int,
    size: int,
    tag: str | None = None,
    status: URLStatus = URLStatus.ALL,
    sort: URLSort = URLSort.NEWEST,
) -> tuple[list[URL], int]:
    """Return one page of the owner's URLs and the total number that match.

    - `status` picks which URLs: all, only active ones (URLManager.active_urls)
      or only expired ones (URLManager.expired_urls).
    - `tag`, if given, keeps only URLs with a tag of that name, ignoring case.
    - `sort` orders them: newest first, or most clicked first
      (URLManager.popular_urls).

    The total counts the same filtered URLs. Pages are numbered from 1, and
    ties are broken by id, so pages never overlap or skip rows.
    """
    base_queries = {
        URLStatus.ALL: select(URL),
        URLStatus.ACTIVE: URLManager.active_urls(),
        URLStatus.EXPIRED: URLManager.expired_urls(),
    }
    query = base_queries[status].where(URL.owner_id == owner.id)
    if tag:
        query = query.where(URL.tags.any(func.lower(Tag.name) == tag.lower()))

    total = db.scalar(select(func.count()).select_from(query.subquery()))

    if sort == URLSort.POPULAR:
        query = URLManager.popular_urls(query)
    else:
        query = query.order_by(URL.created_at.desc())
    query = query.order_by(URL.id.desc()).offset((page - 1) * size).limit(size)

    urls = list(db.scalars(URLManager.with_owner_and_tags(query)).all())
    return urls, total


def update_url(db: Session, short_code: str, payload: URLUpdate, user: User) -> URL:
    """Update only the fields the client sent, and return the updated URL.

    Raises 404 if the short code does not exist, 403 if the user does not
    own the URL, 410 if it has been deleted, 409 if the new address is one
    the user already shortened, 400 for unknown tags, and 403 if a Free
    user would go over the active URL limit by reviving an expired URL.
    Sending `tags` replaces the URL's tags.
    """
    url = get_url(db, short_code)
    ensure_owner(url, user)
    ensure_not_deleted(url)

    changes = payload.model_dump(exclude_unset=True, exclude={"tags"})
    if "original_url" in changes:
        changes["original_url"] = str(payload.original_url)
        ensure_not_already_shortened(db, user, changes["original_url"], ignore_url_id=url.id)

    for field, value in changes.items():
        setattr(url, field, value)

    if payload.tags is not None:
        url.tags = get_tags(db, payload.tags)

    if "expires_at" in changes:
        db.flush()
        ensure_within_active_url_limit(db, user)

    db.commit()
    invalidate_redirect(url.short_code)
    return url


def deactivate_url(db: Session, short_code: str, user: User) -> None:
    """Delete a URL by deactivating it, keeping its click history.

    Deletion is final: a deleted URL stops redirecting and can no longer be
    changed. Raises 404 if the short code does not exist, 403 if the user
    does not own the URL, and 410 if it was already deleted.
    """
    url = get_url(db, short_code)
    ensure_owner(url, user)
    ensure_not_deleted(url)
    url.is_active = False
    db.commit()
    invalidate_redirect(url.short_code)


def archive_expired_urls(db: Session) -> int:
    """Archive every active URL that has expired, and return how many there were.

    Each one is deactivated and stamped with `archived_at`, in a single
    UPDATE statement run by the database. Their cached redirects are then
    removed. Run nightly by Celery Beat (see `app.tasks.maintenance`).
    """
    expired_ids = (
        URLManager.expired_urls()
        .where(URL.is_active.is_(True))
        .with_only_columns(URL.id)
    )
    archived_codes = db.scalars(
        update(URL)
        .where(URL.id.in_(expired_ids))
        .values(is_active=False, archived_at=func.now())
        .returning(URL.short_code)
    ).all()
    db.commit()

    for short_code in archived_codes:
        invalidate_redirect(short_code)
    return len(archived_codes)


# ---------- Redirects (cache-aside) ----------


class RedirectTarget(NamedTuple):
    """What a redirect needs to know about a short code: where to go, and
    which URL to record the click against."""

    url_id: int
    original_url: str


def redirect_cache_key(short_code: str) -> str:
    """Return the Redis key that caches a short code's redirect target."""
    return f"redirect:{short_code}"


def invalidate_redirect(short_code: str) -> None:
    """Remove a short code's cached redirect, so the next visit reads the database.

    Called after every change that can affect where, or whether, a short
    code redirects: updating and deleting a URL.
    """
    cache_delete(redirect_cache_key(short_code))


def cache_ttl_for(url: URL) -> int:
    """Return how long a URL's redirect may stay cached, in seconds.

    Never longer than REDIRECT_CACHE_TTL_SECONDS, and never past the URL's
    expiry, so an expired URL can't keep redirecting from the cache.
    """
    if url.expires_at is None:
        return REDIRECT_CACHE_TTL_SECONDS
    seconds_left = int((url.expires_at - datetime.now(timezone.utc)).total_seconds())
    return max(1, min(REDIRECT_CACHE_TTL_SECONDS, seconds_left))


def get_redirect_target(db: Session, short_code: str) -> RedirectTarget:
    """Return where a short code redirects to, checking Redis before the database.

    1. Check Redis. If the short code is cached, return it immediately.
    2. Otherwise, look up the active URL in the database (404 if it is
       unknown, deleted or expired), cache it, and return it.

    Only redirectable URLs are cached; a 404 is never cached.
    """
    key = redirect_cache_key(short_code)

    cached = cache_get(key)
    if cached is not None:
        return RedirectTarget(**cached)

    url = db.scalar(URLManager.active_urls().where(URL.short_code == short_code))
    if url is None:
        raise HTTPException(status_code=404, detail="URL not found")

    target = RedirectTarget(url_id=url.id, original_url=url.original_url)
    cache_set(key, target._asdict(), cache_ttl_for(url))
    return target


def record_click(
    db: Session,
    url_id: int,
    ip_address: str,
    user_agent: str,
    referrer: str | None,
) -> None:
    """Save one visit to a URL and add 1 to its click count.

    Runs in a Celery worker (see `app.tasks.clicks`), not during the redirect.

    The visitor's city and country are looked up from their IP address; if
    that fails, they are stored as unknown. The click and the count change
    are saved in one transaction, and the count is incremented in SQL, so
    simultaneous clicks are never lost.
    """
    location = lookup_location(ip_address)

    db.add(
        Click(
            url_id=url_id,
            ip_address=ip_address,
            user_agent=user_agent,
            referrer=referrer,
            city=location.city,
            country=location.country,
        )
    )
    db.execute(update(URL).where(URL.id == url_id).values(click_count=URL.click_count + 1))
    db.commit()