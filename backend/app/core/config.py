"""Environment-based application configuration using Pydantic v2."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ENV_FILE = REPO_ROOT / ".env"

VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
ALLOWED_DB_SCHEMES = {"postgresql+psycopg", "postgresql"}


def redact_database_url(url: str) -> str:
    """Mask password in a database URL before logging or display."""
    parsed = urlparse(url)
    if not parsed.password:
        return url
    netloc = parsed.netloc.replace(f":{parsed.password}@", ":***@")
    return parsed._replace(netloc=netloc).geturl()


class Settings(BaseSettings):
    """Validated runtime settings loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=str(DEFAULT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    APP_NAME: str = "Sovereign AI Workbench"
    APP_ENV: Literal["development", "testing", "production"] = "development"
    DEBUG: bool = False
    API_HOST: str = "127.0.0.1"
    API_PORT: int = Field(default=8000, ge=1, le=65535)

    # Security
    JWT_SECRET_KEY: SecretStr = Field(..., min_length=16)
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=60, ge=1, le=1440)

    # Database
    POSTGRES_DB: str = Field(..., min_length=1)
    POSTGRES_USER: str = Field(..., min_length=1)
    POSTGRES_PASSWORD: SecretStr = Field(..., min_length=1)
    POSTGRES_HOST: str = "127.0.0.1"
    POSTGRES_PORT: int = Field(default=5432, ge=1, le=65535)
    DATABASE_URL: SecretStr = Field(..., min_length=10)

    # Local AI (Ollama — strictly on-premise)
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_GENERATION_MODEL: str = "qwen2.5:3b"
    OLLAMA_EMBEDDING_MODEL: str = "nomic-embed-text"
    OLLAMA_CONNECT_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0.0, le=60.0)
    OLLAMA_REQUEST_TIMEOUT_SECONDS: float = Field(default=60.0, gt=0.0, le=300.0)

    # Controlled agent execution guardrails
    AGENT_MAX_ITERATIONS: int = Field(default=5, ge=1, le=5)
    AGENT_TOOL_TIMEOUT_SECONDS: int = Field(default=15, ge=1, le=120)

    # Document ingestion & local RAG chunking/embedding
    MAX_UPLOAD_SIZE_MB: int = Field(default=25, ge=1, le=200)
    DOCUMENT_STORAGE_PATH: str = "./storage/documents"
    RAG_CHUNK_SIZE_CHARS: int = Field(default=1000, ge=200, le=8000)
    RAG_CHUNK_OVERLAP_CHARS: int = Field(default=150, ge=0, le=2000)
    RAG_EMBEDDING_BATCH_SIZE: int = Field(default=32, ge=1, le=256)

    # Logging
    LOG_LEVEL: str = "INFO"

    @field_validator("LOG_LEVEL")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        """Normalize and validate standard Python logging level names."""
        normalized = value.strip().upper()
        if normalized not in VALID_LOG_LEVELS:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(VALID_LOG_LEVELS)}")
        return normalized

    @field_validator("JWT_SECRET_KEY", "POSTGRES_PASSWORD")
    @classmethod
    def reject_placeholder_secrets(cls, value: SecretStr, info) -> SecretStr:
        """Reject obvious unedited template placeholder secrets."""
        raw = value.get_secret_value().strip()
        if not raw or raw.startswith("CHANGE_ME_"):
            raise ValueError(f"{info.field_name} must be configured with a non-placeholder value.")
        return value

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        """Ensure DATABASE_URL uses a valid PostgreSQL SQLAlchemy scheme without leaking secrets."""
        raw = value.get_secret_value().strip()
        if "CHANGE_ME_" in raw:
            raise ValueError("DATABASE_URL contains an unedited placeholder password.")
        parsed = urlparse(raw)
        if parsed.scheme not in ALLOWED_DB_SCHEMES:
            raise ValueError(
                "DATABASE_URL must use a PostgreSQL driver scheme "
                "('postgresql+psycopg' or 'postgresql')."
            )
        if not parsed.hostname or not parsed.path.strip("/"):
            raise ValueError("DATABASE_URL must include both a hostname and a database name.")
        return value

    @model_validator(mode="after")
    def validate_local_ollama_url(self) -> "Settings":
        """Ensure OLLAMA_BASE_URL is a valid on-premise HTTP(S) URL without secrets."""
        cleaned = self.OLLAMA_BASE_URL.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("OLLAMA_BASE_URL must be a valid local HTTP/HTTPS URL.")
        if parsed.username or parsed.password:
            raise ValueError("OLLAMA_BASE_URL must not contain embedded credentials.")
        hostname = (parsed.hostname or "").lower()
        forbidden_hosts = {
            "api.openai.com",
            "api.anthropic.com",
            "generativelanguage.googleapis.com",
            "api.cohere.com",
            "api.mistral.ai",
        }
        if hostname in forbidden_hosts:
            raise ValueError("External cloud AI API endpoints are prohibited.")
        self.OLLAMA_BASE_URL = cleaned.rstrip("/")
        if self.RAG_CHUNK_OVERLAP_CHARS >= self.RAG_CHUNK_SIZE_CHARS:
            raise ValueError(
                "RAG_CHUNK_OVERLAP_CHARS must be strictly less than RAG_CHUNK_SIZE_CHARS."
            )
        return self

    @property
    def sqlalchemy_database_url(self) -> str:
        """Return a psycopg-normalized SQLAlchemy URL for PostgreSQL connections."""
        raw = self.DATABASE_URL.get_secret_value().strip()
        if raw.startswith("postgresql://"):
            return raw.replace("postgresql://", "postgresql+psycopg://", 1)
        return raw


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings loaded from environment / `.env`."""
    return Settings()


async def get_settings_dep() -> Settings:
    """Async FastAPI dependency wrapper returning cached application settings."""
    return get_settings()
