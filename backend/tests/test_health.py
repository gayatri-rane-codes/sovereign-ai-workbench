"""Tests for FastAPI startup, /health, /health/db, and safe database error handling."""

import logging
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.db.session import check_database_health
from app.main import create_app


async def test_app_startup_and_liveness_health_endpoint(
    valid_test_settings: Settings,
) -> None:
    """Application starts cleanly and /health reports liveness without claiming DB health."""
    app = create_app(settings_override=valid_test_settings)
    async with app.router.lifespan_context(app):
        assert app.state.db_engine is not None
        assert app.state.db_session_factory is not None

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == valid_test_settings.APP_NAME
    assert body["environment"] == "testing"
    assert body["on_premise_inference"] is True
    assert body["read_only_advisory"] is True
    assert body["database_checked"] is False


async def test_database_health_returns_200_with_mocked_select_one(
    valid_test_settings: Settings,
) -> None:
    """Mocked engine test: /health/db returns 200 when `SELECT 1` returns 1."""
    app = create_app(settings_override=valid_test_settings)
    async with app.router.lifespan_context(app):
        mock_connection = MagicMock()
        mock_connection.execute.return_value.scalar.return_value = 1
        mock_engine = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_connection
        app.state.db_engine = mock_engine

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/health/db")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "connected",
        "detail": "PostgreSQL connectivity verified.",
    }
    mock_connection.execute.assert_called_once()


async def test_database_health_returns_503_when_unreachable_and_masks_secrets(
    valid_test_settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Unreachable/failing DB returns 503 and never leaks credentials or raw exception details."""
    sensitive_secret = "leaked_db_secret_999"
    app = create_app(settings_override=valid_test_settings)

    with caplog.at_level(logging.ERROR):
        async with app.router.lifespan_context(app):
            mock_engine = MagicMock()
            mock_engine.connect.side_effect = OperationalError(
                "SELECT 1",
                {},
                RuntimeError(f"password authentication failed for {sensitive_secret} at 10.0.0.5"),
            )
            app.state.db_engine = mock_engine

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                response = await client.get("/health/db")

    assert response.status_code == 503
    body = response.json()
    assert body == {
        "status": "unavailable",
        "database": "unreachable",
        "detail": "Database connectivity check failed.",
    }
    assert sensitive_secret not in response.text
    assert "OperationalError" not in response.text
    assert "10.0.0.5" not in response.text
    assert sensitive_secret not in caplog.text


async def test_database_health_returns_503_when_engine_missing(
    valid_test_settings: Settings,
) -> None:
    """If startup DB engine initialization failed (None), /health/db returns 503 safely."""
    app = create_app(settings_override=valid_test_settings)
    async with app.router.lifespan_context(app):
        app.state.db_engine = None
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/health/db")

    assert response.status_code == 503
    assert response.json() == {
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


async def test_app_startup_handles_broken_engine_factory_safely(
    valid_test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If create_db_engine raises at startup, app still boots and /health/db returns 503."""

    def _broken_engine(_url: str):
        raise ValueError("simulated startup config failure")

    monkeypatch.setattr("app.main.create_db_engine", _broken_engine)

    app = create_app(settings_override=valid_test_settings)
    async with app.router.lifespan_context(app):
        assert app.state.db_engine is None
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            liveness = await client.get("/health")
            db_resp = await client.get("/health/db")

    assert liveness.status_code == 200
    assert db_resp.status_code == 503
    assert db_resp.json()["database"] == "unreachable"
