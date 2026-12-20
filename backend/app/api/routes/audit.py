"""Read-only administrator endpoint for querying the append-only audit trail."""

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.rbac import Capability, require_capability
from app.db.session import get_db_dep
from app.models.user import User
from app.schemas.audit import AuditLogListResponse, AuditLogResponse
from app.services.audit_service import query_audit_logs

router = APIRouter(prefix="/api/v1/audit-logs", tags=["audit"])
_require_audit_admin = require_capability(Capability.VIEW_AUDIT_TRAIL)


@router.get("", response_model=AuditLogListResponse, status_code=status.HTTP_200_OK)
async def list_audit_logs(
    action: str | None = Query(default=None, max_length=100),
    resource_type: str | None = Query(default=None, max_length=64),
    outcome: str | None = Query(default=None, max_length=32),
    user_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _current_admin: User = Depends(_require_audit_admin),
    db: Session = Depends(get_db_dep),
) -> AuditLogListResponse:
    """Return paginated immutable audit log entries (ADMIN only, strictly read-only)."""
    items, total = query_audit_logs(
        db,
        action=action,
        resource_type=resource_type,
        outcome=outcome,
        user_id=user_id,
        limit=limit,
        offset=offset,
    )
    return AuditLogListResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=[AuditLogResponse.model_validate(item) for item in items],
    )
