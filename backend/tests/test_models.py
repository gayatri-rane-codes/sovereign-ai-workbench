"""Tests for SQLAlchemy 2.0 ORM models, metadata, constraints, and relationships."""

from sqlalchemy import DateTime, UniqueConstraint

import app.models as models_pkg
from app.db.base import Base
from app.models import (
    Alert,
    Asset,
    AuditLog,
    DiagnosticSession,
    DiagnosticTrace,
    Document,
    DocumentChunk,
    ErrorLog,
    MachineEvent,
    MaintenanceRecord,
    TelemetryReading,
    User,
    UserMachineScope,
)
from app.models.operations import _prevent_audit_log_delete, _prevent_audit_log_update

EXPECTED_TABLES = {
    "users",
    "user_machine_scopes",
    "assets",
    "telemetry_readings",
    "alerts",
    "machine_events",
    "error_logs",
    "maintenance_records",
    "audit_logs",
    "diagnostic_sessions",
    "diagnostic_traces",
    "documents",
    "document_chunks",
}


def test_all_nine_orm_models_importable_and_registered() -> None:
    """All core + Day 11 + Day 15 ORM models import cleanly and register in Base.metadata."""
    assert len(EXPECTED_TABLES) == 13
    assert set(Base.metadata.tables.keys()) == EXPECTED_TABLES
    for model_cls in (
        User,
        UserMachineScope,
        Asset,
        TelemetryReading,
        Alert,
        MachineEvent,
        ErrorLog,
        MaintenanceRecord,
        AuditLog,
        DiagnosticSession,
        DiagnosticTrace,
        Document,
        DocumentChunk,
    ):
        assert model_cls.__name__ in models_pkg.__all__


def test_foreign_key_relationships_and_cascades() -> None:
    """Expected foreign keys and SQLAlchemy relationships are configured properly."""
    scope_fks = {
        fk.column.table.name: fk.ondelete for fk in UserMachineScope.__table__.foreign_keys
    }
    assert scope_fks == {"users": "CASCADE", "assets": "CASCADE"}

    for child_model in (TelemetryReading, Alert, MachineEvent, MaintenanceRecord):
        fks = {fk.column.table.name: fk.ondelete for fk in child_model.__table__.foreign_keys}
        assert fks == {"assets": "CASCADE"}

    error_fks = {fk.column.table.name: fk.ondelete for fk in ErrorLog.__table__.foreign_keys}
    assert error_fks == {"assets": "SET NULL"}

    audit_fks = {fk.column.table.name: fk.ondelete for fk in AuditLog.__table__.foreign_keys}
    assert audit_fks == {"users": "SET NULL"}

    doc_fks = {fk.column.table.name: fk.ondelete for fk in Document.__table__.foreign_keys}
    assert doc_fks == {"assets": "CASCADE", "users": "SET NULL"}

    chunk_fks = {fk.column.table.name: fk.ondelete for fk in DocumentChunk.__table__.foreign_keys}
    assert chunk_fks == {"documents": "CASCADE"}

    assert "machine_scopes" in User.__mapper__.relationships
    assert "audit_logs" in User.__mapper__.relationships
    assert "telemetry_readings" in Asset.__mapper__.relationships
    assert "alerts" in Asset.__mapper__.relationships
    assert "machine_events" in Asset.__mapper__.relationships
    assert "error_logs" in Asset.__mapper__.relationships
    assert "maintenance_records" in Asset.__mapper__.relationships
    assert "chunks" in Document.__mapper__.relationships
    assert "document" in DocumentChunk.__mapper__.relationships


def test_unique_constraints_and_indexes_defined() -> None:
    """Unique constraints enforce email, asset_id, scopes, doc hashes/keys, and chunk indexes."""
    user_email_idx = next(idx for idx in User.__table__.indexes if idx.name == "ix_users_email")
    assert user_email_idx.unique is True

    asset_id_idx = next(idx for idx in Asset.__table__.indexes if idx.name == "ix_assets_asset_id")
    assert asset_id_idx.unique is True

    doc_sha_idx = next(
        idx for idx in Document.__table__.indexes if idx.name == "ix_documents_sha256_checksum"
    )
    assert doc_sha_idx.unique is True

    doc_key_idx = next(
        idx for idx in Document.__table__.indexes if idx.name == "ix_documents_storage_key"
    )
    assert doc_key_idx.unique is True

    scope_uqs = [
        c for c in UserMachineScope.__table__.constraints if isinstance(c, UniqueConstraint)
    ]
    assert any({col.name for col in uq.columns} == {"user_id", "asset_id"} for uq in scope_uqs)

    chunk_uqs = [c for c in DocumentChunk.__table__.constraints if isinstance(c, UniqueConstraint)]
    assert any(
        {col.name for col in uq.columns} == {"document_id", "chunk_index"} for uq in chunk_uqs
    )


def test_required_columns_and_timezone_aware_timestamps() -> None:
    """Critical columns are NOT NULL and every timestamp column uses timezone=True."""
    required_by_table = {
        "users": {"id", "name", "email", "department", "role", "hashed_password", "is_active"},
        "user_machine_scopes": {"id", "user_id", "asset_id", "created_at"},
        "assets": {"id", "asset_id", "is_simulated"},
        "telemetry_readings": {
            "id",
            "asset_id",
            "sensor_type",
            "value",
            "unit",
            "fault_scenario",
            "is_simulated",
            "recorded_at",
        },
        "alerts": {"id", "asset_id", "alert_type", "severity", "description", "status"},
        "machine_events": {"id", "asset_id", "event_type", "description", "event_timestamp"},
        "error_logs": {"id", "error_code", "error_category", "error_message", "severity"},
        "maintenance_records": {
            "id",
            "asset_id",
            "maintenance_type",
            "description",
            "maintenance_date",
            "status",
        },
        "audit_logs": {"id", "action", "resource_type", "outcome", "created_at"},
        "documents": {
            "id",
            "original_filename",
            "storage_key",
            "file_format",
            "mime_type",
            "file_size_bytes",
            "sha256_checksum",
            "asset_id",
            "machine_id",
            "machine_type",
            "department",
            "version",
            "access_level",
            "status",
            "chunk_count",
            "created_at",
            "updated_at",
        },
        "document_chunks": {
            "id",
            "document_id",
            "chunk_index",
            "chunk_text",
            "machine_id",
            "machine_type",
            "department",
            "version",
            "access_level",
            "created_at",
        },
    }

    for table_name, required_cols in required_by_table.items():
        table = Base.metadata.tables[table_name]
        for col_name in required_cols:
            assert table.c[col_name].nullable is False, f"{table_name}.{col_name} must be NOT NULL"

    for table in Base.metadata.tables.values():
        for col in table.columns:
            if isinstance(col.type, DateTime):
                assert col.type.timezone is True, f"{table.name}.{col.name} must be timezone-aware"


def test_audit_log_orm_immutability_listeners_raise() -> None:
    """AuditLog ORM event listeners reject in-place updates and deletes."""
    entry = AuditLog(action="LOGIN", resource_type="user", outcome="SUCCESS")
    try:
        _prevent_audit_log_update(None, None, entry)
        raise AssertionError("Expected ValueError for AuditLog update")
    except ValueError as exc:
        assert "append-only" in str(exc)

    try:
        _prevent_audit_log_delete(None, None, entry)
        raise AssertionError("Expected ValueError for AuditLog delete")
    except ValueError as exc:
        assert "append-only" in str(exc)
