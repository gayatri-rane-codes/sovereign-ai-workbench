"""Pydantic v2 schemas for industrial assets."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class AssetResponse(BaseModel):
    """Read-only industrial asset summary response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    asset_id: str
    machine_name: str | None
    machine_type: str | None
    manufacturer: str | None
    model: str | None
    location: str | None
    department: str | None
    operational_status: str | None
    is_simulated: bool
    created_at: datetime
    updated_at: datetime
