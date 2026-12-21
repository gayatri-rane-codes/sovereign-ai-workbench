"""Structured JSON logging configuration and safe request correlation context."""

import json
import logging
import re
import sys
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

_REQUEST_ID_CTX: ContextVar[str | None] = ContextVar("request_id", default=None)
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def sanitize_request_id(candidate: str | None) -> str:
    """Return a validated request ID or generate a fresh UUID hex identifier."""
    if candidate is not None:
        cleaned = candidate.strip()
        if _SAFE_REQUEST_ID_RE.match(cleaned):
            return cleaned
    return uuid.uuid4().hex


def set_request_id(request_id: str | None) -> Any:
    """Bind the active request ID to the current async/thread context."""
    return _REQUEST_ID_CTX.set(request_id)


def reset_request_id(token: Any) -> None:
    """Restore the previous request ID context token."""
    _REQUEST_ID_CTX.reset(token)


def get_request_id() -> str | None:
    """Return the active request correlation identifier, if bound."""
    return _REQUEST_ID_CTX.get()


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line structured JSON objects."""

    RESERVED_ATTRS = frozenset(
        {
            "args",
            "asctime",
            "created",
            "exc_info",
            "exc_text",
            "filename",
            "funcName",
            "levelname",
            "levelno",
            "lineno",
            "module",
            "msecs",
            "message",
            "msg",
            "name",
            "pathname",
            "process",
            "processName",
            "relativeCreated",
            "stack_info",
            "thread",
            "threadName",
            "taskName",
        }
    )

    def __init__(self, app_env: str = "development") -> None:
        super().__init__()
        self.app_env = app_env

    def format(self, record: logging.LogRecord) -> str:
        """Serialize a log record into JSON without exposing raw exception secrets."""
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "env": self.app_env,
            "message": record.getMessage(),
        }
        active_request_id = get_request_id()
        if active_request_id is not None and "request_id" not in record.__dict__:
            payload["request_id"] = active_request_id
        for key, value in record.__dict__.items():
            if key not in self.RESERVED_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__
        return json.dumps(payload, default=str)


def configure_logging(log_level: str = "INFO", app_env: str = "development") -> None:
    """Configure root and uvicorn loggers to emit structured JSON to stdout."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(StructuredJsonFormatter(app_env=app_env))

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(level)
    root_logger.addHandler(handler)

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access", "sqlalchemy.engine"):
        sub_logger = logging.getLogger(logger_name)
        sub_logger.handlers.clear()
        sub_logger.propagate = True
        if logger_name == "sqlalchemy.engine":
            sub_logger.setLevel(logging.WARNING)
