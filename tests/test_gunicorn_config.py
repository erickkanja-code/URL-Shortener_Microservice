"""Tests for the Gunicorn settings in gunicorn.conf.py."""

import runpy
from pathlib import Path

GUNICORN_CONFIG = Path(__file__).parent.parent / "gunicorn.conf.py"


def load_config() -> dict:
    """Run gunicorn.conf.py and return the settings it defines."""
    return runpy.run_path(str(GUNICORN_CONFIG))


def test_runs_fastapi_with_uvicorn_workers():
    config = load_config()

    assert config["worker_class"] == "uvicorn_worker.UvicornWorker"
    assert config["bind"] == "0.0.0.0:8000"


def test_worker_count_comes_from_web_concurrency(monkeypatch):
    monkeypatch.setenv("WEB_CONCURRENCY", "4")

    assert load_config()["workers"] == 4


def test_worker_count_defaults_to_two(monkeypatch):
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)

    assert load_config()["workers"] == 2


def test_gunicorn_logs_json_like_the_app():
    logconfig = load_config()["logconfig_dict"]

    assert logconfig["formatters"]["json"]["()"] == "pythonjsonlogger.json.JsonFormatter"
    assert logconfig["loggers"]["gunicorn.error"]["propagate"] is True