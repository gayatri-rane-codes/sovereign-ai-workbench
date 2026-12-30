"""Shared domain enumerations for Sovereign AI Workbench ORM models."""

from enum import StrEnum


class UserRole(StrEnum):
    """Supported backend RBAC user roles."""

    VIEWER = "VIEWER"
    ENGINEER = "ENGINEER"
    ADMIN = "ADMIN"


class SensorType(StrEnum):
    """Monitored industrial telemetry sensor channels."""

    TEMPERATURE = "temperature"
    VIBRATION = "vibration"
    PRESSURE = "pressure"
    RPM = "rpm"
    MOTOR_CURRENT = "motor_current"


class FaultScenario(StrEnum):
    """Supported deterministic industrial fault simulation profiles."""

    NORMAL = "NORMAL"
    OVERHEATING = "OVERHEATING"
    HIGH_VIBRATION = "HIGH_VIBRATION"
    LOW_PRESSURE = "LOW_PRESSURE"
    MOTOR_OVERCURRENT = "MOTOR_OVERCURRENT"
    COMBINED_OVERHEATING_VIBRATION = "COMBINED_OVERHEATING_VIBRATION"


class SeverityLevel(StrEnum):
    """Standard severity classifications for alerts and error logs."""

    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class AlertStatus(StrEnum):
    """Lifecycle states for industrial alerts."""

    ACTIVE = "ACTIVE"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"


class MaintenanceStatus(StrEnum):
    """Lifecycle states for industrial maintenance records."""

    SCHEDULED = "SCHEDULED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class DiagnosticSessionStatus(StrEnum):
    """Lifecycle states for bounded agentic diagnostic sessions."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    MAX_ITERATIONS_REACHED = "MAX_ITERATIONS_REACHED"


class DocumentFormat(StrEnum):
    """Supported local Knowledge Base source document formats."""

    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    MD = "md"
    CSV = "csv"


class DocumentStatus(StrEnum):
    """Processing lifecycle states for Knowledge Base documents."""

    UPLOADED = "UPLOADED"
    INDEXING = "INDEXING"
    INDEXED = "INDEXED"
    FAILED = "FAILED"
