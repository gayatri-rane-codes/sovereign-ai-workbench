"""Administrator-only user and machine-scope management endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.rbac import Capability, require_capability
from app.db.session import get_db_dep
from app.models.user import User
from app.schemas.auth import (
    AdminCreateUserRequest,
    AssignMachineScopesRequest,
    UserResponse,
)
from app.services.auth_service import (
    EmailAlreadyExistsError,
    UnknownAssetError,
    UserNotFoundError,
    assign_user_machines,
    create_user_by_admin,
    list_users,
)

router = APIRouter(prefix="/api/v1/admin/users", tags=["admin-users"])
_require_user_admin = require_capability(Capability.MANAGE_USERS_AND_SCOPES)


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def admin_create_user(
    payload: AdminCreateUserRequest,
    current_admin: User = Depends(_require_user_admin),
    db: Session = Depends(get_db_dep),
) -> UserResponse:
    """Create a user with explicit role and machine scopes (ADMIN only)."""
    try:
        user = create_user_by_admin(db, payload, actor_user_id=current_admin.id)
    except EmailAlreadyExistsError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except UnknownAssetError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return UserResponse.from_orm_user(user)


@router.get(
    "",
    response_model=list[UserResponse],
    status_code=status.HTTP_200_OK,
)
async def admin_list_users(
    _current_admin: User = Depends(_require_user_admin),
    db: Session = Depends(get_db_dep),
) -> list[UserResponse]:
    """List all platform users and their assigned machine scopes (ADMIN only)."""
    return [UserResponse.from_orm_user(user) for user in list_users(db)]


@router.put(
    "/{user_id}/machines",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_assign_user_machines(
    user_id: uuid.UUID,
    payload: AssignMachineScopesRequest,
    current_admin: User = Depends(_require_user_admin),
    db: Session = Depends(get_db_dep),
) -> UserResponse:
    """Assign authorized industrial machine scopes to a user (ADMIN only)."""
    try:
        user = assign_user_machines(
            db,
            user_id,
            payload.machine_ids,
            actor_user_id=current_admin.id,
        )
    except UserNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except UnknownAssetError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return UserResponse.from_orm_user(user)
