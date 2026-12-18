"""Server-side RBAC, current-user authentication, and machine-scope dependencies."""

import uuid
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings, get_settings_dep
from app.core.security import TokenValidationError, decode_access_token
from app.db.session import get_db_dep
from app.models.asset import Asset
from app.models.enums import UserRole
from app.models.user import User, UserMachineScope

_bearer_scheme = HTTPBearer(auto_error=False)


def _unauthorized(detail: str = "Could not validate credentials.") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db_dep),
    settings: Settings = Depends(get_settings_dep),
) -> User:
    """Validate Bearer JWT and return the active User loaded from PostgreSQL."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("Authentication credentials were not provided.")

    try:
        payload = decode_access_token(credentials.credentials, settings)
        user_id = uuid.UUID(payload["sub"])
    except (TokenValidationError, ValueError) as exc:
        raise _unauthorized("Invalid or expired authentication token.") from exc

    stmt = (
        select(User)
        .options(selectinload(User.machine_scopes).joinedload(UserMachineScope.asset))
        .where(User.id == user_id)
    )
    user = db.scalar(stmt)
    if user is None or not user.is_active:
        raise _unauthorized("Could not validate credentials.")

    return user


def require_roles(
    *allowed_roles: UserRole,
) -> Callable[..., Coroutine[Any, Any, User]]:
    """Build a FastAPI dependency enforcing server-side role membership."""
    allowed_values = frozenset(role.value for role in allowed_roles)

    async def _role_guard(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_values:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions to access this resource.",
            )
        return current_user

    return _role_guard


require_admin = require_roles(UserRole.ADMIN)


def get_authorized_machine_ids(user: User) -> list[str]:
    """Return sorted asset_id strings explicitly assigned to a user."""
    return sorted(scope.asset.asset_id for scope in user.machine_scopes if scope.asset is not None)


async def enforce_machine_access(
    asset_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db_dep),
) -> Asset:
    """Enforce backend machine-level isolation for the requested asset_id."""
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
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access to the requested machine is denied.",
        )
    return asset
