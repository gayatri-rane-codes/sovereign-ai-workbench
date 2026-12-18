"""RBAC- and machine-scope-protected industrial asset endpoints."""

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.rbac import (
    enforce_machine_access,
    get_authorized_machine_ids,
    get_current_user,
)
from app.db.session import get_db_dep
from app.models.asset import Asset
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.asset import AssetResponse

router = APIRouter(prefix="/api/v1/assets", tags=["assets"])


@router.get("", response_model=list[AssetResponse], status_code=status.HTTP_200_OK)
async def list_accessible_assets(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db_dep),
) -> list[Asset]:
    """List industrial assets visible to the authenticated user."""
    if current_user.role == UserRole.ADMIN.value:
        return list(db.scalars(select(Asset).order_by(Asset.asset_id.asc())))

    authorized_ids = get_authorized_machine_ids(current_user)
    if not authorized_ids:
        return []
    return list(
        db.scalars(
            select(Asset).where(Asset.asset_id.in_(authorized_ids)).order_by(Asset.asset_id.asc())
        )
    )


@router.get("/{asset_id}", response_model=AssetResponse, status_code=status.HTTP_200_OK)
async def get_asset_detail(
    asset: Asset = Depends(enforce_machine_access),
) -> Asset:
    """Return an industrial asset only if authorized by RBAC and machine scope."""
    return asset
