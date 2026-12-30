"""SQLAlchemy ORM model registry for Sovereign AI Workbench."""

from app.models.asset import Asset
from app.models.diagnostic import DiagnosticSession, DiagnosticTrace
from app.models.enums import (
    AlertStatus,
    DiagnosticSessionStatus,
    DocumentFormat,
    DocumentStatus,
    FaultScenario,
    MaintenanceStatus,
    SensorType,
    SeverityLevel,
    UserRole,
)
from app.models.knowledge_base import EMBEDDING_DIMENSION, Document, DocumentChunk
from app.models.operations import (
    Alert,
    AuditLog,
    ErrorLog,
    MachineEvent,
    MaintenanceRecord,
)
from app.models.telemetry import TelemetryReading
from app.models.user import User, UserMachineScope

__all__ = [
    "Alert",
    "AlertStatus",
    "Asset",
    "AuditLog",
    "DiagnosticSession",
    "DiagnosticSessionStatus",
    "DiagnosticTrace",
    "Document",
    "DocumentChunk",
    "DocumentFormat",
    "DocumentStatus",
    "EMBEDDING_DIMENSION",
    "ErrorLog",
    "FaultScenario",
    "MachineEvent",
    "MaintenanceRecord",
    "MaintenanceStatus",
    "SensorType",
    "SeverityLevel",
    "TelemetryReading",
    "User",
    "UserMachineScope",
    "UserRole",
]
