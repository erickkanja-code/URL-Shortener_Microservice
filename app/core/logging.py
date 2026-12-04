"""Structured JSON logging for the API, the Celery worker and Celery Beat.

Every log line is one JSON object written to standard output, for example:

    {"level": "WARNING", "logger": "app.security", "message": "login failed",
     "email": "ann@example.com", "timestamp": "2026-12-02T10:15:03.120Z"}

Values passed with `extra={...}` become fields of their own, so log tools
can search and filter on them (every 500 error, every failed login for one
email) instead of matching text.

Loggers used by the app:
- app.requests: one line per HTTP request; unhandled errors (500s)
- app.security: security warnings (failed logins, rejected tokens,
  denied permissions, rate limits, unsafe URLs)
- app.*: everything else, named after the module that logs it
"""

import logging.config

from app.core.config import LOG_LEVEL

SECURITY_LOGGER_NAME = "app.security"


def logging_config() -> dict:
    """Return the logging setup as a dictionary, in `logging.config.dictConfig` format.

    Used by `configure_logging` below, and by Gunicorn (see gunicorn.conf.py),
    so Gunicorn's own messages are JSON too.
    """
    return {
        "version": 1,
        # Keep loggers that libraries already created, and route them through ours.
        "disable_existing_loggers": False,
        "formatters": {
            "json": {
                "()": "pythonjsonlogger.json.JsonFormatter",
                "fmt": "{levelname}{name}{message}",
                "style": "{",
                "rename_fields": {"levelname": "level", "name": "logger"},
                "timestamp": True,
            },
        },
        "handlers": {
            "stdout": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
                "formatter": "json",
            },
        },
        # Every logger passes its records up to the root logger, which
        # writes them once, as JSON.
        "root": {"level": LOG_LEVEL, "handlers": ["stdout"]},
        "loggers": {
            # Uvicorn installs its own text handlers; replace them with ours.
            "uvicorn": {"handlers": [], "propagate": True},
            "uvicorn.error": {"handlers": [], "propagate": True},
            # Gunicorn's messages (workers starting, restarting, timing out).
            "gunicorn.error": {"handlers": [], "propagate": True},
            # app.requests already logs every request, with more detail.
            "uvicorn.access": {"handlers": [], "propagate": True, "level": "WARNING"},
            "gunicorn.access": {"handlers": [], "propagate": True, "level": "WARNING"},
        },
    }


def configure_logging() -> None:
    """Send every log record, from the app and its libraries, to stdout as JSON.

    Call once at startup, before anything is logged. Safe to call again.
    """
    logging.config.dictConfig(logging_config())