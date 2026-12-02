"""Tests for structured logging: the JSON format, request logs, 500 errors
and security warnings."""

import json
import logging

from pythonjsonlogger.json import JsonFormatter

from app.api import redirect
from app.core.logging import SECURITY_LOGGER_NAME, configure_logging
from tests.helpers import LOGIN_ENDPOINT, TEST_PASSWORD, URLS_ENDPOINT, create_url, url_detail


def records(caplog, logger_name: str, message: str) -> list[logging.LogRecord]:
    """Return the captured log records from one logger with one message."""
    return [r for r in caplog.records if r.name == logger_name and r.getMessage() == message]


# ---------- The JSON format ----------

def test_log_lines_are_json_with_extra_fields_as_their_own_keys():
    configure_logging()
    formatter = logging.getLogger().handlers[0].formatter
    record = logging.LogRecord(
        "app.security", logging.WARNING, __file__, 1, "login failed", None, None
    )
    record.email = "ann@example.com"

    line = json.loads(formatter.format(record))

    assert isinstance(formatter, JsonFormatter)
    assert line["level"] == "WARNING"
    assert line["logger"] == "app.security"
    assert line["message"] == "login failed"
    assert line["email"] == "ann@example.com"
    assert "timestamp" in line


# ---------- Request logs ----------

def test_every_request_is_logged_with_its_details(client, caplog, user_headers):
    caplog.set_level(logging.INFO)

    client.get(URLS_ENDPOINT, headers=user_headers)

    [record] = records(caplog, "app.requests", "request handled")
    assert record.method == "GET"
    assert record.path == URLS_ENDPOINT
    assert record.status_code == 200
    assert record.duration_ms >= 0


# ---------- 500 errors ----------

def test_unhandled_error_is_logged_and_returns_a_generic_500(client, caplog, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("database password is hunter2")

    monkeypatch.setattr(redirect.url_service, "get_redirect_target", broken)

    response = client.get("/abc1234/")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}  # no internal details
    [record] = records(caplog, "app.requests", "unhandled error")
    assert record.levelno == logging.ERROR
    assert record.status_code == 500
    assert record.path == "/abc1234/"
    assert record.exc_info is not None  # the traceback is in the log, not the response


# ---------- Security warnings ----------

def test_failed_login_is_a_security_warning_without_the_password(client, caplog, user):
    client.post(LOGIN_ENDPOINT, json={"email": user.email, "password": "wrong-password"})
    client.post(LOGIN_ENDPOINT, json={"email": "nobody@example.com", "password": TEST_PASSWORD})

    failures = records(caplog, SECURITY_LOGGER_NAME, "login failed")
    assert [(r.email, r.reason) for r in failures] == [
        (user.email, "wrong_password"),
        ("nobody@example.com", "unknown_email"),
    ]
    everything_logged = str([vars(record) for record in caplog.records])
    assert "wrong-password" not in everything_logged
    assert TEST_PASSWORD not in everything_logged


def test_successful_login_logs_no_security_warning(client, caplog, user):
    client.post(LOGIN_ENDPOINT, json={"email": user.email, "password": TEST_PASSWORD})

    assert records(caplog, SECURITY_LOGGER_NAME, "login failed") == []


def test_invalid_token_is_a_security_warning(client, caplog):
    client.get(URLS_ENDPOINT, headers={"Authorization": "Bearer not-a-real-token"})

    [record] = records(caplog, SECURITY_LOGGER_NAME, "request refused")
    assert record.status_code == 401
    assert record.path == URLS_ENDPOINT


def test_permission_denied_is_a_security_warning(
    client, caplog, user_headers, other_user_headers
):
    short_code = create_url(client, other_user_headers)["short_code"]

    client.delete(url_detail(short_code), headers=user_headers)

    [record] = records(caplog, SECURITY_LOGGER_NAME, "request refused")
    assert record.status_code == 403
    assert record.method == "DELETE"


def test_rate_limit_is_a_security_warning(client, caplog, user):
    for _ in range(6):
        client.post(LOGIN_ENDPOINT, json={"email": user.email, "password": "wrong-password"})

    refused = records(caplog, SECURITY_LOGGER_NAME, "request refused")
    assert [r.status_code for r in refused] == [401] * 5 + [429]


def test_unsafe_url_is_a_security_warning(client, caplog, user_headers):
    response = client.post(
        URLS_ENDPOINT, json={"original_url": "http://192.168.0.1/admin"}, headers=user_headers
    )

    assert response.status_code == 422
    [record] = records(caplog, SECURITY_LOGGER_NAME, "unsafe URL rejected")
    assert record.host == "192.168.0.1"


def test_successful_requests_log_no_security_warnings(client, caplog, user_headers):
    create_url(client, user_headers)
    client.get(URLS_ENDPOINT, headers=user_headers)

    assert [r for r in caplog.records if r.name == SECURITY_LOGGER_NAME] == []