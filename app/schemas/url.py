"""Schemas for creating, updating and returning URLs.

Every URL submitted to the API passes through `SafeHttpUrl`, which
sanitizes it before any business logic runs. Expiry dates must be in the
future, text fields have surrounding whitespace stripped, and request bodies
with unknown fields are rejected.
"""

import ipaddress
import logging
from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, NoReturn

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, HttpUrl, model_validator

from app.core.logging import SECURITY_LOGGER_NAME
from app.schemas.tag import TagResponse
from app.schemas.user import OwnerResponse

MAX_URL_LENGTH = 2048  # matches the size of the original_url column

security_logger = logging.getLogger(SECURITY_LOGGER_NAME)


def reject_unsafe_url(url: HttpUrl, reason: str) -> NoReturn:
    """Log a security warning about an unsafe URL, then reject it with a 422."""
    security_logger.warning("unsafe URL rejected", extra={"host": url.host, "reason": reason})
    raise ValueError(reason)


def check_url_is_safe(url: HttpUrl) -> HttpUrl:
    """Reject URLs that are too long, contain credentials, or point to private networks.

    By the time this runs, HttpUrl has already trimmed whitespace, normalized
    the URL and rejected every scheme except http and https (so values like
    "javascript:..." never get here). A ValueError becomes a 422 response.
    Credentials and private addresses are logged as security warnings.
    """
    if len(str(url)) > MAX_URL_LENGTH:
        raise ValueError(f"URL must be at most {MAX_URL_LENGTH} characters")

    if url.username or url.password:
        reject_unsafe_url(url, "URL must not contain a username or password")

    host = (url.host or "").strip("[]")  # IPv6 hosts come wrapped in brackets
    if host == "localhost" or host.endswith(".localhost"):
        reject_unsafe_url(url, "URL must not point to localhost")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return url  # a domain name, not an IP address

    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_unspecified:
        reject_unsafe_url(url, "URL must not point to a private or local network address")
    return url


SafeHttpUrl = Annotated[HttpUrl, AfterValidator(check_url_is_safe)]
"""An http(s) URL that has been sanitized by `check_url_is_safe`."""


def check_expiry_is_in_the_future(expires_at: datetime) -> datetime:
    """Reject expiry dates that are not in the future.

    A date sent without a timezone is treated as UTC, the same way the
    database would store it. A ValueError becomes a 422 response.
    """
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc):
        raise ValueError("expires_at must be in the future")
    return expires_at


FutureDatetime = Annotated[datetime, AfterValidator(check_expiry_is_in_the_future)]
"""A date and time that must be in the future."""


class URLStatus(StrEnum):
    """Which of a user's URLs to list."""

    ALL = "all"
    ACTIVE = "active"  # active and not expired
    EXPIRED = "expired"  # past their expiry date


class URLSort(StrEnum):
    """How to order a list of URLs."""

    NEWEST = "newest"
    POPULAR = "popular"  # most clicks first


class URLCreate(BaseModel):
    """Request body for creating a short URL.

    The owner is always the logged-in user, taken from the access token.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    original_url: SafeHttpUrl
    custom_alias: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{3,10}$")
    title: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=500)
    expires_at: FutureDatetime | None = None
    tags: list[str] = []


class URLUpdate(BaseModel):
    """Request body for updating a URL.

    Every field is optional, and only the fields actually sent are changed.
    Sending null clears an optional field (for example, `expires_at: null`
    removes the expiry). A URL is deleted only through DELETE, so there is
    no `is_active` field here.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    original_url: SafeHttpUrl | None = None
    title: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=500)
    expires_at: FutureDatetime | None = None
    tags: list[str] | None = None

    @model_validator(mode="after")
    def original_url_cannot_be_cleared(self) -> "URLUpdate":
        """Reject `original_url: null`: every URL must point somewhere."""
        if "original_url" in self.model_fields_set and self.original_url is None:
            raise ValueError("original_url cannot be null")
        return self


class URLResponse(BaseModel):
    """A URL as returned by the API, with its owner and tags."""

    model_config = ConfigDict(from_attributes=True)

    short_code: str
    original_url: str
    custom_alias: str | None
    is_active: bool
    expires_at: datetime | None
    title: str | None
    description: str | None
    favicon: str | None
    click_count: int
    created_at: datetime
    archived_at: datetime | None
    owner: OwnerResponse
    tags: list[TagResponse]


class URLListResponse(BaseModel):
    """One page of a user's URLs, with the information needed to paginate."""

    items: list[URLResponse]
    total: int
    page: int
    size: int