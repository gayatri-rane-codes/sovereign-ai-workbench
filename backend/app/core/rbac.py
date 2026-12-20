"""Server-side RBAC permission matrix, document authorization policy, and machine isolation."""

import uuid
from collections.abc import Callable, Coroutine
from enum import StrEnum
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings, get_settings_dep
from app.core.security import TokenValidationError, decode_access_token
from app.db.session import get_db_dep
from app.models.asset import Asset
from app.models.enums import UserRole
from app.models.user import User, UserMachineScope
from app.services.audit_service import record_audit_event

_bearer_scheme = HTTPBearer(auto_error=False)


class Capability(StrEnum):
    """Capabilities governed by the backend RBAC permission matrix."""

    VIEW_ASSETS_TELEMETRY = "VIEW_ASSETS_TELEMETRY"
    RUN_AGENTIC_DIAGNOSTICS = "RUN_AGENTIC_DIAGNOSTICS"
    INJECT_SIMULATED_FAULTS = "INJECT_SIMULATED_FAULTS"
    SEARCH_KNOWLEDGE_BASE = "SEARCH_KNOWLEDGE_BASE"
    MANAGE_KNOWLEDGE_BASE = "MANAGE_KNOWLEDGE_BASE"
    VIEW_AUDIT_TRAIL = "VIEW_AUDIT_TRAIL"
    MANAGE_USERS_AND_SCOPES = "MANAGE_USERS_AND_SCOPES"
    VIEW_SYSTEM_HEALTH = "VIEW_SYSTEM_HEALTH"


class DocumentClassification(StrEnum):
    """Document access_level classifications defined in ADR-008."""

    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    CONFIDENTIAL = "CONFIDENTIAL"
    RESTRICTED = "RESTRICTED"


ROLE_PERMISSIONS: dict[UserRole, frozenset[Capability]] = {
    UserRole.VIEWER: frozenset(
        {
            Capability.VIEW_ASSETS_TELEMETRY,
            Capability.RUN_AGENTIC_DIAGNOSTICS,
            Capability.SEARCH_KNOWLEDGE_BASE,
            Capability.VIEW_SYSTEM_HEALTH,
        }
    ),
    UserRole.ENGINEER: frozenset(
        {
            Capability.VIEW_ASSETS_TELEMETRY,
            Capability.RUN_AGENTIC_DIAGNOSTICS,
            Capability.INJECT_SIMULATED_FAULTS,
            Capability.SEARCH_KNOWLEDGE_BASE,
            Capability.MANAGE_KNOWLEDGE_BASE,
            Capability.VIEW_SYSTEM_HEALTH,
        }
    ),
    UserRole.ADMIN: frozenset(Capability),
}

ROLE_DOCUMENT_CLASSIFICATIONS: dict[UserRole, frozenset[DocumentClassification]] = {
    UserRole.VIEWER: frozenset(
        {
            DocumentClassification.PUBLIC,
            DocumentClassification.INTERNAL,
        }
    ),
    UserRole.ENGINEER: frozenset(
        {
            DocumentClassification.PUBLIC,
            DocumentClassification.INTERNAL,
            DocumentClassification.CONFIDENTIAL,
        }
    ),
    UserRole.ADMIN: frozenset(DocumentClassification),
}


def has_capability(role: str | UserRole, capability: Capability) -> bool:
    """Return True if the given role grants the requested capability."""
    try:
        parsed_role = UserRole(role)
    except ValueError:
        return False
    return capability in ROLE_PERMISSIONS.get(parsed_role, frozenset())


def can_access_document_metadata(
    user: User,
    *,
    classification: DocumentClassification | str,
    department: str | None = None,
    machine_id: str | None = None,
) -> bool:
    """Evaluate ADR-008 multi-dimensional document access (role x class x dept x machine)."""
    try:
        parsed_role = UserRole(user.role)
        parsed_class = DocumentClassification(classification)
    except ValueError:
        return False

    if parsed_class not in ROLE_DOCUMENT_CLASSIFICATIONS.get(parsed_role, frozenset()):
        return False

    if parsed_role == UserRole.ADMIN:
        return True

    if parsed_class == DocumentClassification.INTERNAL:
        if department is not None and department.strip() != user.department.strip():
            return False
    elif parsed_class == DocumentClassification.CONFIDENTIAL:
        if department is None or department.strip() != user.department.strip():
            return False

    if machine_id is not None:
        if machine_id not in set(get_authorized_machine_ids(user)):
            return False

    return True


def _unauthorized(detail: str = "Could not validate credentials.") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db_dep),
    settings: Settings = Depends(get_settings_dep),
) -> User:
    """Validate Bearer JWT and return the active User loaded from PostgreSQL."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        record_audit_event(
            db,
            action="AUTH_TOKEN_REJECTED",
            resource_type="auth",
            outcome="DENIED",
            metadata={"reason": "missing_bearer_token", "path": request.url.path},
            commit=True,
        )
        raise _unauthorized("Authentication credentials were not provided.")

    try:
        payload = decode_access_token(credentials.credentials, settings)
        user_id = uuid.UUID(payload["sub"])
    except (TokenValidationError, ValueError) as exc:
        record_audit_event(
            db,
            action="AUTH_TOKEN_REJECTED",
            resource_type="auth",
            outcome="DENIED",
            metadata={"reason": "invalid_or_expired_token", "path": request.url.path},
            commit=True,
        )
        raise _unauthorized("Invalid or expired authentication token.") from exc

    stmt = (
        select(User)
        .options(selectinload(User.machine_scopes).joinedload(UserMachineScope.asset))
        .where(User.id == user_id)
    )
    user = db.scalar(stmt)
    if user is None or not user.is_active:
        record_audit_event(
            db,
            action="AUTH_TOKEN_REJECTED",
            resource_type="auth",
            user_id=user.id if user is not None else None,
            outcome="DENIED",
            metadata={"reason": "inactive_or_unknown_user", "path": request.url.path},
            commit=True,
        )
        raise _unauthorized("Could not validate credentials.")

    return user


def require_roles(
    *allowed_roles: UserRole,
) -> Callable[..., Coroutine[Any, Any, User]]:
    """Build a FastAPI dependency enforcing server-side role membership with audit logging."""
    allowed_values = frozenset(role.value for role in allowed_roles)

    async def _role_guard(
        request: Request,
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db_dep),
    ) -> User:
        if current_user.role not in allowed_values:
            record_audit_event(
                db,
                action="RBAC_AUTHORIZATION_DENIED",
                resource_type="endpoint",
                resource_id=request.url.path,
                user_id=current_user.id,
                outcome="DENIED",
                metadata={
                    "user_role": current_user.role,
                    "required_roles": sorted(allowed_values),
                    "method": request.method,
                },
                commit=True,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions to access this resource.",
            )
        return current_user

    return _role_guard


def require_capability(
    capability: Capability,
) -> Callable[..., Coroutine[Any, Any, User]]:
    """Build a FastAPI dependency enforcing a capability from ROLE_PERMISSIONS."""

    async def _capability_guard(
        request: Request,
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db_dep),
    ) -> User:
        if not has_capability(current_user.role, capability):
            record_audit_event(
                db,
                action="RBAC_AUTHORIZATION_DENIED",
                resource_type="endpoint",
                resource_id=request.url.path,
                user_id=current_user.id,
                outcome="DENIED",
                metadata={
                    "user_role": current_user.role,
                    "required_capability": capability.value,
                    "method": request.method,
                },
                commit=True,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions to access this resource.",
            )
        return current_user

    return _capability_guard


require_admin = require_roles(UserRole.ADMIN)


def get_authorized_machine_ids(user: User) -> list[str]:
    """Return sorted asset_id strings explicitly assigned to a user."""
    return sorted(scope.asset.asset_id for scope in user.machine_scopes if scope.asset is not None)


async def enforce_machine_access(
    asset_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db_dep),
) -> Asset:
    """Enforce backend machine-level isolation and audit unauthorized access attempts."""
    asset = db.scalar(select(Asset).where(Asset.asset_id == asset_id))

    if current_user.role == UserRole.ADMIN.value:
        if asset is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Requested industrial asset was not found.",
            )
        return asset

    authorized_ids = set(get_authorized_machine_ids(current_user))
    if asset is None or asset.asset_id not in authorized_ids:
        record_audit_event(
            db,
            action="MACHINE_ACCESS_DENIED",
            resource_type="asset",
            resource_id=asset_id,
            user_id=current_user.id,
            outcome="DENIED",
            metadata={
                "user_role": current_user.role,
                "path": request.url.path,
                "asset_exists": asset is not None,
            },
            commit=True,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access to the requested machine is denied.",
        )
    return asset
