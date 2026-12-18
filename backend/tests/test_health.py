"""Tests for FastAPI startup, /health, /health/db, and safe database error handling."""

import json
import logging
from collections.abc import Coroutine
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.db.session import check_database_health
from app.main import create_app


def _drive_coro(coro: Coroutine[Any, Any, Any]) -> Any:
    """Drive a socket-free ASGI coroutine to completion without spawning an event loop."""
    try:
        while True:
            coro.send(None)
    except StopIteration as stop:
        return stop.value


def _asgi_get(application: FastAPI, path: str) -> tuple[int, dict[str, Any]]:
    """Invoke the real FastAPI ASGI stack for a GET request and return (status, json_body)."""
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [],
        "scheme": "http",
        "server": ("testserver", 80),
    }

    _drive_coro(application(scope, receive, send))
    start_msg = next(msg for msg in messages if msg["type"] == "http.response.start")
    body_bytes = b"".join(
        msg.get("body", b"") for msg in messages if msg["type"] == "http.response.body"
    )
    return int(start_msg["status"]), json.loads(body_bytes.decode("utf-8"))


def _with_lifespan(application: FastAPI, fn: Any) -> Any:
    """Run `fn()` inside the FastAPI lifespan startup/shutdown context."""
    cm = application.router.lifespan_context(application)
    _drive_coro(cm.__aenter__())
    try:
        return fn()
    finally:
        _drive_coro(cm.__aexit__(None, None, None))


def test_app_startup_and_liveness_health_endpoint(
    valid_test_settings: Settings,
) -> None:
    """Application starts cleanly and /health reports liveness without claiming DB health."""
    app = create_app(settings_override=valid_test_settings)

    def _run() -> tuple[int, dict[str, Any]]:
        assert app.state.db_engine is not None
        assert app.state.db_session_factory is not None
        return _asgi_get(app, "/health")

    status_code, body = _with_lifespan(app, _run)
    assert status_code == 200
    assert body["status"] == "ok"
    assert body["service"] == valid_test_settings.APP_NAME
    assert body["environment"] == "testing"
    assert body["on_premise_inference"] is True
    assert body["read_only_advisory"] is True
    assert body["database_checked"] is False


def test_database_health_returns_200_with_mocked_select_one(
    valid_test_settings: Settings,
) -> None:
    """Mocked engine test: /health/db returns 200 when `SELECT 1` returns 1."""
    app = create_app(settings_override=valid_test_settings)
    mock_connection = MagicMock()
    mock_connection.execute.return_value.scalar.return_value = 1
    mock_engine = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_connection

    def _run() -> tuple[int, dict[str, Any]]:
        app.state.db_engine = mock_engine
        return _asgi_get(app, "/health/db")

    status_code, body = _with_lifespan(app, _run)
    assert status_code == 200
    assert body == {
        "status": "ok",
        "database": "connected",
        "detail": "PostgreSQL connectivity verified.",
    }
    mock_connection.execute.assert_called_once()


def test_database_health_returns_503_when_unreachable_and_masks_secrets(
    valid_test_settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Unreachable/failing DB returns 503 and never leaks credentials or raw exception details."""
    sensitive_secret = "leaked_db_secret_999"
    app = create_app(settings_override=valid_test_settings)
    mock_engine = MagicMock()
    mock_engine.connect.side_effect = OperationalError(
        "SELECT 1",
        {},
        RuntimeError(f"password authentication failed for {sensitive_secret} at 10.0.0.5"),
    )

    def _run() -> tuple[int, dict[str, Any]]:
        app.state.db_engine = mock_engine
        return _asgi_get(app, "/health/db")

    with caplog.at_level(logging.ERROR):
        status_code, body = _with_lifespan(app, _run)

    assert status_code == 503
    assert body == {
        "status": "unavailable",
        "database": "unreachable",
        "detail": "Database connectivity check failed.",
    }
    serialized = json.dumps(body)
    assert sensitive_secret not in serialized
    assert "OperationalError" not in serialized
    assert "10.0.0.5" not in serialized
    assert sensitive_secret not in caplog.text


def test_database_health_returns_503_when_engine_missing(
    valid_test_settings: Settings,
) -> None:
    """If startup DB engine initialization failed (None), /health/db returns 503 safely."""
    app = create_app(settings_override=valid_test_settings)

    def _run() -> tuple[int, dict[str, Any]]:
        app.state.db_engine = None
        return _asgi_get(app, "/health/db")

    status_code, body = _with_lifespan(app, _run)
    assert status_code == 503
    assert body == {
        "status": "unavailable",
        "database": "unreachable",
        "detail": "Database connectivity check failed.",
    }


def test_check_database_health_handles_unexpected_scalar() -> None:
    """Unexpected query scalar result fails health check safely."""
    mock_connection = MagicMock()
    mock_connection.execute.return_value.scalar.return_value = 0
    mock_engine = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_connection

    ok, detail = check_database_health(mock_engine)
    assert ok is False
    assert detail == "Database connectivity check failed."


def test_app_startup_handles_broken_engine_factory_safely(
    valid_test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If create_db_engine raises at startup, app still boots and /health/db returns 503."""

    def _broken_engine(_url: str) -> None:
        raise ValueError("simulated startup config failure")

    monkeypatch.setattr("app.main.create_db_engine", _broken_engine)

    app = create_app(settings_override=valid_test_settings)

    def _run() -> tuple[int, int, dict[str, Any]]:
        assert app.state.db_engine is None
        liveness_status, _ = _asgi_get(app, "/health")
        db_status, db_body = _asgi_get(app, "/health/db")
        return liveness_status, db_status, db_body

    liveness_status, db_status, db_body = _with_lifespan(app, _run)
    assert liveness_status == 200
    assert db_status == 503
    assert db_body["database"] == "unreachable"
