"""Industrial TelemetryReading SQLAlchemy 2.0 ORM model."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import FaultScenario

if TYPE_CHECKING:
    from app.models.asset import Asset


class TelemetryReading(Base):
    """High-volume industrial sensor time-series measurement."""

    __tablename__ = "telemetry_readings"
    __table_args__ = (
        Index(
            "ix_telemetry_readings_asset_sensor_recorded_at",
            "asset_id",
            "sensor_type",
            "recorded_at",
        ),
        Index("ix_telemetry_readings_recorded_at", "recorded_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("assets.id", ondelete="CASCADE"),
        nullable=False,
    )
    sensor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(24), nullable=False)
    fault_scenario: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
        default=FaultScenario.NORMAL.value,
        server_default=FaultScenario.NORMAL.value,
    )
    is_simulated: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=sa.true(),
    )
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    asset: Mapped["Asset"] = relationship(back_populates="telemetry_readings")
