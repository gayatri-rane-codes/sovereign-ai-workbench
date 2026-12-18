"""SQLAlchemy ORM model registry for Sovereign AI Workbench."""

from app.models.asset import Asset
from app.models.enums import (
    AlertStatus,
    FaultScenario,
    MaintenanceStatus,
    SensorType,
    SeverityLevel,
    UserRole,
)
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
