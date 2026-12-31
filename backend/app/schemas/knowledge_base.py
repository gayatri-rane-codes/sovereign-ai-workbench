"""Pydantic v2 contracts for Knowledge Base document metadata and upload responses."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent.schemas import MachineIdStr, _validate_machine_id
from app.core.rbac import DocumentClassification
from app.models.enums import DocumentFormat, DocumentStatus


def _clean_required_text(value: str, *, field_name: str) -> str:
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be blank.")
    return cleaned


class DocumentMetadataInput(BaseModel):
    """Validated upload metadata aligned with ADR-008 and roadmap requirements."""

    model_config = ConfigDict(extra="forbid")

    machine_id: MachineIdStr
    machine_type: str = Field(..., min_length=1, max_length=64)
    department: str = Field(..., min_length=1, max_length=100)
    version: str = Field(..., min_length=1, max_length=64)
    access_level: DocumentClassification

    @field_validator("machine_id")
    @classmethod
    def check_machine_id(cls, value: str) -> str:
        """Enforce strict uppercase industrial asset ID format."""
        return _validate_machine_id(value)

    @field_validator("machine_type")
    @classmethod
    def check_machine_type(cls, value: str) -> str:
        """Normalize and require non-empty machine_type metadata."""
        return _clean_required_text(value, field_name="machine_type")

    @field_validator("department")
    @classmethod
    def check_department(cls, value: str) -> str:
        """Normalize and require non-empty department metadata."""
        return _clean_required_text(value, field_name="department")

    @field_validator("version")
    @classmethod
    def check_version(cls, value: str) -> str:
        """Normalize and require non-empty document version metadata."""
        return _clean_required_text(value, field_name="version")


class DocumentResponse(BaseModel):
    """Sanitized Knowledge Base document metadata (never exposes host filesystem paths)."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    original_filename: str
    storage_key: str
    file_format: DocumentFormat
    mime_type: str
    file_size_bytes: int = Field(..., ge=1)
    sha256_checksum: str
    asset_id: uuid.UUID
    machine_id: str
    machine_type: str
    department: str
    version: str
    access_level: DocumentClassification
    uploaded_by_user_id: uuid.UUID | None = None
    status: DocumentStatus
    chunk_count: int = Field(..., ge=0)
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class DocumentListResponse(BaseModel):
    """Authorized Knowledge Base document inventory list."""

    model_config = ConfigDict(extra="forbid")

    items: list[DocumentResponse]
    total: int = Field(..., ge=0)


class DocumentDeleteResponse(BaseModel):
    """Sanitized confirmation returned after deleting a Knowledge Base document."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    original_filename: str
    machine_id: str
    status: str = "DELETED"


class DocumentIndexResponse(BaseModel):
    """Sanitized result returned after completing local Knowledge Base document indexing."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    original_filename: str
    machine_id: str
    status: DocumentStatus
    chunk_count: int = Field(..., ge=0)
    embedding_model: str
    embedding_dimensions: int = Field(..., ge=1)
    updated_at: datetime
