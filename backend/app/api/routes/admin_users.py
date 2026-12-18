"""Administrator-only user and machine-scope management endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.rbac import require_admin
from app.db.session import get_db_dep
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

router = APIRouter(
    prefix="/api/v1/admin/users",
    tags=["admin-users"],
    dependencies=[Depends(require_admin)],
)


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def admin_create_user(
    payload: AdminCreateUserRequest,
    db: Session = Depends(get_db_dep),
) -> UserResponse:
    """Create a user with explicit role and machine scopes (ADMIN only)."""
    try:
        user = create_user_by_admin(db, payload)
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
    db: Session = Depends(get_db_dep),
) -> UserResponse:
    """Assign authorized industrial machine scopes to a user (ADMIN only)."""
    try:
        user = assign_user_machines(db, user_id, payload.machine_ids)
    except UserNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except UnknownAssetError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return UserResponse.from_orm_user(user)
