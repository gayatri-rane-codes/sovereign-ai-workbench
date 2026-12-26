"""Pydantic v2 input validation schemas and structured output contracts for diagnostic tools."""

import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.models.enums import MaintenanceStatus, SensorType, SeverityLevel

_MACHINE_ID_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9_-]{1,31}$")

MachineIdStr = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=32),
]


def is_valid_machine_id_format(value: str) -> bool:
    """Return True when value matches the strict uppercase machine_id format."""
    return bool(_MACHINE_ID_PATTERN.match(value.strip()))


def _validate_machine_id(value: str) -> str:
    cleaned = value.strip()
    if not _MACHINE_ID_PATTERN.match(cleaned):
        raise ValueError(
            "machine_id must match ^[A-Z0-9][A-Z0-9_-]{1,31}$ using uppercase alphanumeric IDs."
        )
    return cleaned


def _normalize_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class ToolExecutionStatus(StrEnum):
    """Normalized outcome codes returned by the trusted ToolExecutor."""

    SUCCESS = "SUCCESS"
    NOT_FOUND = "NOT_FOUND"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    REJECTED = "REJECTED"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"


class ToolExecutionResult(BaseModel):
    """Structured read-only response emitted by every diagnostic tool execution."""

    model_config = ConfigDict(extra="forbid")

    tool_name: str
    status: ToolExecutionStatus
    data: dict[str, Any] | None = None
    error: str | None = None
    execution_time_ms: float = Field(..., ge=0.0)
    is_simulated: bool | None = None
    data_origin: str | None = None


class MachineTargetInput(BaseModel):
    """Base input schema requiring a strictly validated machine_id."""

    model_config = ConfigDict(extra="forbid")

    machine_id: MachineIdStr

    @field_validator("machine_id")
    @classmethod
    def check_machine_id_format(cls, value: str) -> str:
        """Enforce strict machine_id formatting to prevent malformed input reaching queries."""
        return _validate_machine_id(value)


class GetMachineStatusInput(MachineTargetInput):
    """Arguments for `get_machine_status`."""


class GetLatestSensorDataInput(MachineTargetInput):
    """Arguments for `get_latest_sensor_data`."""

    sensor_type: SensorType | None = None


class GetSensorHistoryInput(MachineTargetInput):
    """Arguments for `get_sensor_history` with bounded time-window and pagination checks."""

    sensor_type: SensorType | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0, le=10_000)

    @model_validator(mode="after")
    def validate_time_window(self) -> "GetSensorHistoryInput":
        """Normalize timestamps to UTC and reject inverted time ranges."""
        self.start_time = _normalize_utc(self.start_time)
        self.end_time = _normalize_utc(self.end_time)
        if self.start_time is not None and self.end_time is not None:
            if self.start_time > self.end_time:
                raise ValueError("start_time must be earlier than or equal to end_time.")
        return self


class GetActiveAlertsInput(MachineTargetInput):
    """Arguments for `get_active_alerts`."""

    severity: SeverityLevel | None = None
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=5000)


class GetMachineEventsInput(MachineTargetInput):
    """Arguments for `get_machine_events`."""

    event_type: str | None = Field(default=None, min_length=1, max_length=64)
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=5000)

    @field_validator("event_type")
    @classmethod
    def check_event_type(cls, value: str | None) -> str | None:
        """Strip event_type and reject whitespace-only filters."""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("event_type filter must not be blank.")
        return cleaned


class GetErrorLogsInput(MachineTargetInput):
    """Arguments for `get_error_logs`."""

    severity: SeverityLevel | None = None
    error_category: str | None = Field(default=None, min_length=1, max_length=64)
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=5000)

    @field_validator("error_category")
    @classmethod
    def check_error_category(cls, value: str | None) -> str | None:
        """Strip error_category and reject whitespace-only filters."""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("error_category filter must not be blank.")
        return cleaned


class GetMaintenanceHistoryInput(MachineTargetInput):
    """Arguments for `get_maintenance_history`."""

    status: MaintenanceStatus | None = None
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=5000)


class GetMachineHealthInput(MachineTargetInput):
    """Arguments for `get_machine_health`."""


class SearchKnowledgeBaseInput(BaseModel):
    """Arguments for `search_knowledge_base` (Phase 3 RAG retrieval stub contract)."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=2, max_length=500)
    machine_id: MachineIdStr | None = None
    top_k: int = Field(default=5, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def check_query_non_blank(cls, value: str) -> str:
        """Reject empty or whitespace-only knowledge-base queries."""
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("query must contain at least 2 non-whitespace characters.")
        return cleaned

    @field_validator("machine_id")
    @classmethod
    def check_optional_machine_id(cls, value: str | None) -> str | None:
        """Validate optional machine_id scope filter when provided."""
        if value is None:
            return None
        return _validate_machine_id(value)
