"""Schemas for the health check endpoint."""

from enum import StrEnum

from pydantic import BaseModel


class HealthStatus(StrEnum):
    """Whether the app, or one service it depends on, is working."""

    OK = "ok"
    UNAVAILABLE = "unavailable"


class HealthResponse(BaseModel):
    """The result of a health check: overall, and for each dependency."""

    status: HealthStatus
    database: HealthStatus
    redis: HealthStatus