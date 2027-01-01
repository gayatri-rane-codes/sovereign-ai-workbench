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


class DocumentCitation(BaseModel):
    """Deterministic source citation metadata linked to a retrieved Knowledge Base chunk."""

    model_config = ConfigDict(extra="forbid")

    document_id: uuid.UUID
    chunk_id: uuid.UUID
    chunk_index: int = Field(..., ge=0)
    filename: str
    page_number: int | None = None
    version: str
    machine_id: str
    machine_type: str
    department: str
    access_level: DocumentClassification
    file_format: DocumentFormat


class SemanticSearchHit(BaseModel):
    """Retrieved document excerpt cleanly separated from citation metadata and relevance score."""

    model_config = ConfigDict(extra="forbid")

    excerpt: str
    relevance_score: float = Field(..., ge=-1.0, le=1.0)
    cosine_distance: float = Field(..., ge=0.0, le=2.0)
    citation: DocumentCitation


class SemanticSearchRequest(BaseModel):
    """Validated natural-language semantic search request for local RAG retrieval."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=2, max_length=500)
    machine_id: MachineIdStr | None = None
    machine_type: str | None = Field(default=None, min_length=1, max_length=64)
    top_k: int = Field(default=5, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def check_query_non_blank(cls, value: str) -> str:
        """Normalize whitespace and reject empty or under-length queries."""
        cleaned = " ".join(value.split()).strip()
        if len(cleaned) < 2:
            raise ValueError("query must contain at least 2 non-whitespace characters.")
        return cleaned

    @field_validator("machine_id")
    @classmethod
    def check_optional_machine_id(cls, value: str | None) -> str | None:
        """Validate optional machine_id filter when provided."""
        if value is None:
            return None
        return _validate_machine_id(value)

    @field_validator("machine_type")
    @classmethod
    def check_optional_machine_type(cls, value: str | None) -> str | None:
        """Normalize optional machine_type filter and reject blank strings."""
        if value is None:
            return None
        return _clean_required_text(value, field_name="machine_type")


class SemanticSearchResponse(BaseModel):
    """Permission-filtered semantic search response with citations and local model metadata."""

    model_config = ConfigDict(extra="forbid")

    query: str
    machine_id_filter: str | None = None
    machine_type_filter: str | None = None
    top_k: int = Field(..., ge=1, le=20)
    total_results: int = Field(..., ge=0)
    embedding_model: str
    embedding_dimensions: int = Field(..., ge=1)
    results: list[SemanticSearchHit]
