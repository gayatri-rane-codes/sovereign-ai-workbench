"""Append-only AuditLog writer, sensitive-data redactor, and read-only query service."""

import hashlib
import logging
import re
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.operations import AuditLog

logger = logging.getLogger(__name__)

REDACTED_VALUE = "[REDACTED]"

SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "jwt",
    "token",
    "authorization",
    "api_key",
    "apikey",
    "database_url",
    "dsn",
    "credential",
    "private_key",
    "salt",
    "hash",
)

_SENSITIVE_STRING_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE),
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"\$argon2(?:id|i|d)\$[^\s\"']+"),
    re.compile(r"postgresql(?:\+psycopg)?://[^\s\"']+", re.IGNORECASE),
)


def hash_identifier(value: str) -> str:
    """Return a short non-reversible SHA-256 prefix for tracking unknown identifiers."""
    normalized = value.strip().lower().encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()[:16]


def _is_sensitive_key(key: str) -> bool:
    lowered = key.strip().lower()
    # Allow explicitly safe non-secret hash prefixes (e.g. identifier_sha256_prefix)
    if lowered == "identifier_sha256_prefix":
        return False
    return any(token in lowered for token in SENSITIVE_KEY_TOKENS)


def _redact_string(value: str) -> str:
    redacted = value
    for pattern in _SENSITIVE_STRING_PATTERNS:
        redacted = pattern.sub(REDACTED_VALUE, redacted)
    return redacted


def _sanitize_value(value: Any) -> Any:
    if isinstance(value, dict):
        return sanitize_audit_metadata(value)
    if isinstance(value, list):
        return [_sanitize_value(item) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_value(item) for item in value]
    if isinstance(value, str):
        return _redact_string(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _redact_string(str(value))


def sanitize_audit_metadata(metadata: dict[str, Any] | None) -> dict[str, Any] | None:
    """Recursively redact sensitive keys, tokens, hashes, and DSNs from metadata."""
    if metadata is None:
        return None
    sanitized: dict[str, Any] = {}
    for raw_key, raw_val in metadata.items():
        key = str(raw_key)
        if _is_sensitive_key(key):
            sanitized[key] = REDACTED_VALUE
        else:
            sanitized[key] = _sanitize_value(raw_val)
    return sanitized


def build_audit_log_entry(
    *,
    action: str,
    resource_type: str,
    outcome: str,
    user_id: uuid.UUID | None = None,
    resource_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """Construct a sanitized AuditLog ORM instance without committing."""
    safe_resource_id = _redact_string(resource_id)[:128] if resource_id is not None else None
    return AuditLog(
        user_id=user_id,
        action=action[:100],
        resource_type=resource_type[:64],
        resource_id=safe_resource_id,
        outcome=outcome[:32],
        metadata_json=sanitize_audit_metadata(metadata),
    )


def record_audit_event(
    db: Session,
    *,
    action: str,
    resource_type: str,
    outcome: str,
    user_id: uuid.UUID | None = None,
    resource_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    commit: bool = True,
) -> AuditLog | None:
    """Persist an append-only audit record safely without breaking auth flows.

    When `commit=False`, the caller manages the enclosing transaction so failed
    business writes roll back alongside their audit event. When `commit=True`,
    this helper commits immediately and absorbs unexpected audit persistence
    failures cleanly after rolling back.
    """
    entry = build_audit_log_entry(
        action=action,
        resource_type=resource_type,
        outcome=outcome,
        user_id=user_id,
        resource_id=resource_id,
        metadata=metadata,
    )
    if not commit:
        db.add(entry)
        return entry

    try:
        db.add(entry)
        db.commit()
        return entry
    except Exception as exc:
        logger.error(
            "Failed to persist audit log entry.",
            extra={"action": action, "error_type": type(exc).__name__},
        )
        try:
            db.rollback()
        except Exception as rollback_exc:
            logger.warning(
                "Failed to roll back session after audit error.",
                extra={"error_type": type(rollback_exc).__name__},
            )
        return None


def query_audit_logs(
    db: Session,
    *,
    action: str | None = None,
    resource_type: str | None = None,
    outcome: str | None = None,
    user_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AuditLog], int]:
    """Query immutable audit trail entries ordered newest-first (ADMIN only)."""
    filters = []
    if action:
        filters.append(AuditLog.action == action.strip())
    if resource_type:
        filters.append(AuditLog.resource_type == resource_type.strip())
    if outcome:
        filters.append(AuditLog.outcome == outcome.strip())
    if user_id is not None:
        filters.append(AuditLog.user_id == user_id)

    count_stmt = select(func.count()).select_from(AuditLog)
    items_stmt = select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    for condition in filters:
        count_stmt = count_stmt.where(condition)
        items_stmt = items_stmt.where(condition)

    total = int(db.scalar(count_stmt) or 0)
    items = list(db.scalars(items_stmt.limit(limit).offset(offset)))
    return items, total
