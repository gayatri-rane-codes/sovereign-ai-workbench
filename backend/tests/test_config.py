"""Tests for Pydantic v2 settings loading, validation, and secret redaction."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings, redact_database_url
from app.db.session import create_db_engine


def _base_env() -> dict[str, str]:
    return {
        "APP_NAME": "Sovereign AI Workbench",
        "APP_ENV": "testing",
        "JWT_SECRET_KEY": "test-only-secret-key-with-sufficient-length",
        "POSTGRES_DB": "sovereign_workbench",
        "POSTGRES_USER": "workbench_app",
        "POSTGRES_PASSWORD": "test_password_value",
        "DATABASE_URL": "postgresql://workbench_app:test_password_value@127.0.0.1:5432/sovereign_workbench",
    }


def test_settings_load_and_normalize_postgresql_scheme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid environment variables load cleanly and normalize postgresql:// to postgresql+psycopg://."""
    for key, val in _base_env().items():
        monkeypatch.setenv(key, val)

    settings = Settings(_env_file=None)
    assert settings.APP_ENV == "testing"
    assert settings.AGENT_MAX_ITERATIONS == 5
    assert settings.sqlalchemy_database_url.startswith("postgresql+psycopg://")
    assert settings.LOG_LEVEL == "INFO"


def test_settings_reject_missing_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing DATABASE_URL raises a Pydantic ValidationError."""
    env = _base_env()
    env.pop("DATABASE_URL")
    for key, val in env.items():
        monkeypatch.setenv(key, val)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    "bad_url",
    [
        "sqlite:///./local.db",
        "mysql://user:pass@localhost:3306/db",
        "postgresql+psycopg://user:CHANGE_ME_LOCAL_DEV_DB_PASSWORD@127.0.0.1:5432/db",
        "postgresql+psycopg://127.0.0.1:5432",
        "not-a-valid-url",
    ],
)
def test_settings_reject_invalid_database_urls(
    monkeypatch: pytest.MonkeyPatch, bad_url: str
) -> None:
    """Non-PostgreSQL, placeholder, or incomplete DATABASE_URL values are rejected."""
    env = _base_env()
    env["DATABASE_URL"] = bad_url
    for key, val in env.items():
        monkeypatch.setenv(key, val)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_reject_placeholder_jwt_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """Placeholder JWT_SECRET_KEY values are rejected at startup."""
    env = _base_env()
    env["JWT_SECRET_KEY"] = "CHANGE_ME_GENERATE_RANDOM_48_BYTE_SECRET"
    for key, val in env.items():
        monkeypatch.setenv(key, val)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_enforce_agent_max_iterations_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    """AGENT_MAX_ITERATIONS cannot exceed the hard guardrail of 5."""
    env = _base_env()
    env["AGENT_MAX_ITERATIONS"] = "6"
    for key, val in env.items():
        monkeypatch.setenv(key, val)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_reject_invalid_log_level(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unsupported LOG_LEVEL fails validation."""
    env = _base_env()
    env["LOG_LEVEL"] = "VERBOSE_TRACE"
    for key, val in env.items():
        monkeypatch.setenv(key, val)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_redact_database_url_masks_password() -> None:
    """Database URL redaction removes plaintext password before logging."""
    raw = "postgresql+psycopg://workbench_app:super_secret_pw@127.0.0.1:5432/sovereign_workbench"
    redacted = redact_database_url(raw)
    assert "super_secret_pw" not in redacted
    assert ":***@" in redacted
    assert "127.0.0.1:5432/sovereign_workbench" in redacted


def test_create_db_engine_rejects_non_postgresql_url() -> None:
    """Database engine factory refuses non-PostgreSQL dialects."""
    with pytest.raises(ValueError, match="PostgreSQL"):
        create_db_engine("sqlite:///./should_fail.db")
