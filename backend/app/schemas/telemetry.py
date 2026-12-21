"""Pydantic v2 contracts for simulated industrial telemetry, alerts, events, and faults."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import AlertStatus, FaultScenario, SensorType, SeverityLevel


class TelemetryReadingResponse(BaseModel):
    """Single sensor measurement explicitly tagged as simulated."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    asset_id: str
    sensor_type: SensorType | str
    value: float
    unit: str
    fault_scenario: FaultScenario | str
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    recorded_at: datetime
    metadata_json: dict[str, Any] | None = None


class LatestTelemetryResponse(BaseModel):
    """Latest readings across monitored sensor channels for one industrial asset."""

    asset_id: str
    fault_scenario: FaultScenario | str
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    readings: list[TelemetryReadingResponse]


class TelemetryHistoryResponse(BaseModel):
    """Paginated historical telemetry readings for one asset."""

    asset_id: str
    total: int
    limit: int
    offset: int
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    items: list[TelemetryReadingResponse]


class AlertResponse(BaseModel):
    """Operational alert linked to an asset."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    asset_id: str
    alert_type: str
    severity: SeverityLevel | str
    description: str
    status: AlertStatus | str
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    created_at: datetime
    resolved_at: datetime | None = None


class AlertListResponse(BaseModel):
    """Paginated list of asset alerts."""

    asset_id: str
    total: int
    limit: int
    offset: int
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    items: list[AlertResponse]


class MachineEventResponse(BaseModel):
    """Machine operational lifecycle or simulator event."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    asset_id: str
    event_type: str
    description: str
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    event_timestamp: datetime
    metadata_json: dict[str, Any] | None = None


class MachineEventListResponse(BaseModel):
    """Paginated list of machine events."""

    asset_id: str
    total: int
    limit: int
    offset: int
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    items: list[MachineEventResponse]


class ErrorLogResponse(BaseModel):
    """Sanitized equipment/simulated error log record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    error_code: str
    asset_id: str | None
    error_category: str
    error_message: str
    severity: SeverityLevel | str
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    occurred_at: datetime
    metadata_json: dict[str, Any] | None = None


class ErrorLogListResponse(BaseModel):
    """Paginated list of equipment error logs."""

    asset_id: str
    total: int
    limit: int
    offset: int
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    items: list[ErrorLogResponse]


class MaintenanceRecordResponse(BaseModel):
    """Maintenance activity record for an industrial asset."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    asset_id: str
    maintenance_type: str
    description: str
    maintenance_date: datetime
    technician: str | None
    status: str
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    created_at: datetime
    metadata_json: dict[str, Any] | None = None


class MaintenanceRecordListResponse(BaseModel):
    """Paginated list of maintenance records."""

    asset_id: str
    total: int
    limit: int
    offset: int
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    items: list[MaintenanceRecordResponse]


class AssetSimulatorStatusResponse(BaseModel):
    """Summary of current simulated state for a machine."""

    asset_id: str
    fault_scenario: FaultScenario | str
    active_alert_count: int
    total_readings: int
    latest_recorded_at: datetime | None
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"


class FaultInjectRequest(BaseModel):
    """Request to inject a deterministic simulated fault scenario on an asset."""

    model_config = ConfigDict(extra="forbid")

    fault_scenario: FaultScenario
    tick_count: int = Field(default=1, ge=1, le=50)


class SimulateTicksRequest(BaseModel):
    """Request to generate deterministic simulated telemetry ticks."""

    model_config = ConfigDict(extra="forbid")

    tick_count: int = Field(default=1, ge=1, le=50)
    fault_scenario: FaultScenario | None = None


class SimulationExecutionResponse(BaseModel):
    """Outcome of a simulated tick generation or fault injection command."""

    asset_id: str
    fault_scenario: FaultScenario | str
    ticks_generated: int
    readings_created: int
    alerts_triggered: int
    alerts_resolved: int
    is_simulated: bool = True
    data_origin: Literal["SIMULATED"] = "SIMULATED"
    latest_readings: list[TelemetryReadingResponse]
