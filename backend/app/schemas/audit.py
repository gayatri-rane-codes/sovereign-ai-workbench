"""Pydantic v2 schemas for immutable audit trail responses."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class AuditLogResponse(BaseModel):
    """Read-only audit log entry returned to administrators."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID | None
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    created_at: datetime
    metadata_json: dict[str, Any] | None


class AuditLogListResponse(BaseModel):
    """Paginated read-only audit trail response."""

    total: int
    limit: int
    offset: int
    items: list[AuditLogResponse]
