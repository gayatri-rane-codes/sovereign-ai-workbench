"""Pydantic v2 contracts for seven-section diagnostic reports and persistent sessions."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent.schemas import MachineIdStr, _validate_machine_id
from app.models.enums import DiagnosticSessionStatus


class DiagnosticReport(BaseModel):
    """Authoritative ADR-005 seven-section read-only diagnostic output."""

    model_config = ConfigDict(extra="forbid")

    observed_telemetry: list[str] = Field(default_factory=list)
    exact_sensor_readings: list[str] = Field(default_factory=list)
    document_evidence_and_citations: list[str] = Field(default_factory=list)
    root_cause_hypotheses: list[str] = Field(default_factory=list)
    recommended_physical_checks: list[str] = Field(default_factory=list)
    confidence: Literal["LOW", "MEDIUM", "HIGH"]
    data_limitations: list[str] = Field(default_factory=list)


class DiagnosticSessionCreateRequest(BaseModel):
    """Request payload for creating and running a bounded diagnostic session."""

    model_config = ConfigDict(extra="forbid")

    target_machine_id: MachineIdStr
    diagnostic_query: str = Field(..., min_length=3, max_length=2000)

    @field_validator("target_machine_id")
    @classmethod
    def check_target_machine_id(cls, value: str) -> str:
        """Enforce uppercase alphanumeric asset identifier format."""
        return _validate_machine_id(value)

    @field_validator("diagnostic_query")
    @classmethod
    def check_diagnostic_query(cls, value: str) -> str:
        """Reject whitespace-only diagnostic queries."""
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("diagnostic_query must contain at least 3 non-whitespace characters.")
        return cleaned


class DiagnosticTraceResponse(BaseModel):
    """Sanitized operational trace entry exposed to callers (zero private CoT)."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    iteration_number: int = Field(..., ge=1)
    tool_name: str
    sanitized_args: dict[str, Any] = Field(default_factory=dict)
    status: str
    duration_ms: float = Field(..., ge=0.0)
    result_summary: str
    error_category: str | None = None
    created_at: datetime


class DiagnosticSessionResponse(BaseModel):
    """Full persisted diagnostic session and ordered operational execution traces."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    asset_id: uuid.UUID
    target_machine_id: str
    created_by_user_id: uuid.UUID | None = None
    diagnostic_query: str
    status: DiagnosticSessionStatus
    iteration_count: int = Field(..., ge=0)
    max_iterations: int = Field(..., ge=1, le=5)
    final_report: DiagnosticReport | None = None
    error_category: str | None = None
    error_message: str | None = None
    is_simulated: bool = True
    data_origin: str
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    traces: list[DiagnosticTraceResponse] = Field(default_factory=list)
