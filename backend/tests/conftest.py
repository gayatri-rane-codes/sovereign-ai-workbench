"""Shared pytest fixtures for Sovereign AI Workbench backend tests."""

import pytest

from app.core.config import Settings


@pytest.fixture
def valid_test_settings() -> Settings:
    """Return isolated Settings loaded solely from explicit test arguments (not host `.env`)."""
    return Settings(
        _env_file=None,
        APP_NAME="Sovereign AI Workbench Test",
        APP_ENV="testing",
        DEBUG=False,
        API_HOST="127.0.0.1",
        API_PORT=8000,
        JWT_SECRET_KEY="test-only-non-production-jwt-secret-key-value",
        JWT_ALGORITHM="HS256",
        ACCESS_TOKEN_EXPIRE_MINUTES=30,
        POSTGRES_DB="sovereign_workbench_test",
        POSTGRES_USER="test_user",
        POSTGRES_PASSWORD="test_only_db_password",
        POSTGRES_HOST="127.0.0.1",
        POSTGRES_PORT=5432,
        DATABASE_URL="postgresql+psycopg://test_user:test_only_db_password@127.0.0.1:5432/sovereign_workbench_test",
        OLLAMA_BASE_URL="http://127.0.0.1:11434",
        OLLAMA_GENERATION_MODEL="qwen2.5:3b",
        OLLAMA_EMBEDDING_MODEL="nomic-embed-text",
        AGENT_MAX_ITERATIONS=5,
        AGENT_TOOL_TIMEOUT_SECONDS=15,
        MAX_UPLOAD_SIZE_MB=25,
        DOCUMENT_STORAGE_PATH="./storage/documents",
        LOG_LEVEL="INFO",
    )
