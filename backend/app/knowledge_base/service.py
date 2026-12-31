"""Knowledge Base upload, extraction, chunking, embedding indexing, and management services."""

import re
import uuid

from fastapi import Depends
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.ai import ModelRouter
from app.core.config import Settings, get_settings_dep
from app.core.rbac import (
    DocumentClassification,
    can_access_document_metadata,
    get_authorized_machine_ids,
)
from app.knowledge_base.chunking import DocumentChunkingError, chunk_extracted_document
from app.knowledge_base.embeddings import (
    DocumentEmbeddingError,
    generate_validated_chunk_embeddings,
)
from app.knowledge_base.extraction import DocumentExtractionError, extract_document_text
from app.knowledge_base.storage import DocumentStorageError, LocalDocumentStorage
from app.knowledge_base.validation import DocumentValidationError, validate_uploaded_document
from app.models.asset import Asset
from app.models.enums import DocumentFormat, DocumentStatus, UserRole
from app.models.knowledge_base import EMBEDDING_DIMENSION, Document, DocumentChunk
from app.models.user import User
from app.schemas.knowledge_base import (
    DocumentDeleteResponse,
    DocumentIndexResponse,
    DocumentMetadataInput,
    DocumentResponse,
)
from app.services.audit_service import _redact_string, record_audit_event


class AssetNotFoundError(LookupError):
    """Raised when an ADMIN references a non-existent industrial asset."""


class DocumentAuthorizationError(PermissionError):
    """Raised when RBAC, machine scope, department, or classification denies KB access."""


class DuplicateDocumentError(ValueError):
    """Raised when an uploaded file matches an existing SHA-256 checksum."""


class DocumentPersistenceError(RuntimeError):
    """Raised when local storage or database persistence fails safely."""


class DocumentAlreadyIndexingError(RuntimeError):
    """Raised when a document is already actively transitioning through INDEXING."""


def get_document_storage_dep(
    settings: Settings = Depends(get_settings_dep),
) -> LocalDocumentStorage:
    """Resolve LocalDocumentStorage configured from application Settings."""
    return LocalDocumentStorage.from_settings(settings)


def to_document_response(document: Document) -> DocumentResponse:
    """Serialize ORM Document without exposing host filesystem storage paths."""
    return DocumentResponse(
        id=document.id,
        original_filename=document.original_filename,
        storage_key=document.storage_key,
        file_format=DocumentFormat(document.file_format),
        mime_type=document.mime_type,
        file_size_bytes=document.file_size_bytes,
        sha256_checksum=document.sha256_checksum,
        asset_id=document.asset_id,
        machine_id=document.machine_id,
        machine_type=document.machine_type,
        department=document.department,
        version=document.version,
        access_level=DocumentClassification(document.access_level),
        uploaded_by_user_id=document.uploaded_by_user_id,
        status=DocumentStatus(document.status),
        chunk_count=document.chunk_count,
        error_message=document.error_message,
        created_at=document.created_at,
        updated_at=document.updated_at,
    )


def _safe_record_failure_audit(
    db: Session,
    *,
    action: str,
    resource_id: str,
    user_id: uuid.UUID,
    error_type: str,
    request_path: str,
    outcome: str = "ERROR",
) -> None:
    """Record failure/denial audit safely without masking the original storage/DB error."""
    try:
        record_audit_event(
            db,
            action=action,
            resource_type="document",
            resource_id=resource_id,
            user_id=user_id,
            outcome=outcome,
            metadata={
                "error_type": error_type,
                "path": request_path,
            },
            commit=True,
        )
    except Exception:
        db.rollback()


def _resolve_upload_asset_and_authorize(
    db: Session,
    *,
    current_user: User,
    metadata: DocumentMetadataInput,
    request_path: str,
) -> Asset:
    """Verify target machine existence, machine scope, and ADR-008 metadata classification."""
    asset = db.scalar(select(Asset).where(Asset.asset_id == metadata.machine_id))

    if current_user.role == UserRole.ADMIN.value:
        if asset is None:
            raise AssetNotFoundError("Requested industrial asset was not found.")
    else:
        authorized_ids = set(get_authorized_machine_ids(current_user))
        if asset is None or asset.asset_id not in authorized_ids:
            record_audit_event(
                db,
                action="MACHINE_ACCESS_DENIED",
                resource_type="asset",
                resource_id=metadata.machine_id,
                user_id=current_user.id,
                outcome="DENIED",
                metadata={
                    "user_role": current_user.role,
                    "path": request_path,
                    "asset_exists": asset is not None,
                },
                commit=True,
            )
            raise DocumentAuthorizationError("Access to the requested machine is denied.")

    if not can_access_document_metadata(
        current_user,
        classification=metadata.access_level,
        department=metadata.department,
        machine_id=asset.asset_id,
    ):
        record_audit_event(
            db,
            action="KB_DOCUMENT_UPLOAD_DENIED",
            resource_type="document",
            resource_id=asset.asset_id,
            user_id=current_user.id,
            outcome="DENIED",
            metadata={
                "user_role": current_user.role,
                "machine_id": asset.asset_id,
                "department": metadata.department,
                "access_level": metadata.access_level.value,
                "path": request_path,
            },
            commit=True,
        )
        raise DocumentAuthorizationError(
            "Insufficient permissions for the requested document classification or department."
        )

    return asset


async def upload_knowledge_document(
    db: Session,
    *,
    settings: Settings,
    current_user: User,
    upload: UploadFile,
    metadata: DocumentMetadataInput,
    request_path: str,
    storage: LocalDocumentStorage | None = None,
) -> Document:
    """Validate, authorize, deduplicate, persist locally, and catalog an uploaded document."""
    asset = _resolve_upload_asset_and_authorize(
        db,
        current_user=current_user,
        metadata=metadata,
        request_path=request_path,
    )

    try:
        validated = await validate_uploaded_document(
            upload,
            max_upload_size_mb=settings.MAX_UPLOAD_SIZE_MB,
        )
    except DocumentValidationError as exc:
        record_audit_event(
            db,
            action="KB_DOCUMENT_UPLOAD_REJECTED",
            resource_type="document",
            resource_id=asset.asset_id,
            user_id=current_user.id,
            outcome="DENIED",
            metadata={
                "error_code": exc.error_code,
                "machine_id": asset.asset_id,
                "path": request_path,
            },
            commit=True,
        )
        raise

    existing = db.scalar(
        select(Document).where(Document.sha256_checksum == validated.sha256_checksum)
    )
    if existing is not None:
        record_audit_event(
            db,
            action="KB_DOCUMENT_DUPLICATE_REJECTED",
            resource_type="document",
            resource_id=str(existing.id),
            user_id=current_user.id,
            outcome="DENIED",
            metadata={
                "machine_id": asset.asset_id,
                "sha256_checksum": validated.sha256_checksum,
                "path": request_path,
            },
            commit=True,
        )
        raise DuplicateDocumentError(
            "A document with identical content checksum already exists in the Knowledge Base."
        )

    resolved_storage = storage or LocalDocumentStorage.from_settings(settings)
    document_id = uuid.uuid4()
    storage_key = resolved_storage.build_storage_key(document_id, validated.file_format)

    try:
        resolved_storage.save_bytes(storage_key=storage_key, raw_bytes=validated.raw_bytes)
    except DocumentStorageError as exc:
        db.rollback()
        _safe_record_failure_audit(
            db,
            action="KB_DOCUMENT_UPLOAD_FAILED",
            resource_id=asset.asset_id,
            user_id=current_user.id,
            error_type=type(exc).__name__,
            request_path=request_path,
        )
        raise DocumentPersistenceError("Failed to store uploaded document safely.") from exc

    document = Document(
        id=document_id,
        original_filename=validated.original_filename,
        storage_key=storage_key,
        file_format=validated.file_format.value,
        mime_type=validated.mime_type,
        file_size_bytes=validated.file_size_bytes,
        sha256_checksum=validated.sha256_checksum,
        asset_id=asset.id,
        machine_id=asset.asset_id,
        machine_type=metadata.machine_type,
        department=metadata.department,
        version=metadata.version,
        access_level=metadata.access_level.value,
        uploaded_by_user_id=current_user.id,
        status=DocumentStatus.UPLOADED.value,
        chunk_count=0,
    )

    try:
        db.add(document)
        db.flush()
        record_audit_event(
            db,
            action="KB_DOCUMENT_UPLOADED",
            resource_type="document",
            resource_id=str(document.id),
            user_id=current_user.id,
            outcome="SUCCESS",
            metadata={
                "machine_id": asset.asset_id,
                "machine_type": metadata.machine_type,
                "department": metadata.department,
                "version": metadata.version,
                "access_level": metadata.access_level.value,
                "file_format": validated.file_format.value,
                "file_size_bytes": validated.file_size_bytes,
                "sha256_checksum": validated.sha256_checksum,
                "storage_key": storage_key,
            },
            commit=False,
        )
        db.commit()
        db.refresh(document)
        return document
    except IntegrityError as exc:
        db.rollback()
        resolved_storage.delete_file(storage_key)
        _safe_record_failure_audit(
            db,
            action="KB_DOCUMENT_DUPLICATE_REJECTED",
            resource_id=asset.asset_id,
            user_id=current_user.id,
            error_type=type(exc).__name__,
            request_path=request_path,
            outcome="DENIED",
        )
        raise DuplicateDocumentError(
            "A document with identical content checksum already exists in the Knowledge Base."
        ) from exc
    except Exception as exc:
        db.rollback()
        resolved_storage.delete_file(storage_key)
        _safe_record_failure_audit(
            db,
            action="KB_DOCUMENT_UPLOAD_FAILED",
            resource_id=asset.asset_id,
            user_id=current_user.id,
            error_type=type(exc).__name__,
            request_path=request_path,
        )
        raise DocumentPersistenceError("Failed to persist uploaded document metadata.") from exc


def list_accessible_documents(
    db: Session,
    *,
    current_user: User,
    machine_id: str | None = None,
    request_path: str,
) -> list[Document]:
    """Return uploaded documents filtered by role, classification, department, and scope."""
    if machine_id is not None and current_user.role != UserRole.ADMIN.value:
        authorized_ids = set(get_authorized_machine_ids(current_user))
        if machine_id not in authorized_ids:
            record_audit_event(
                db,
                action="MACHINE_ACCESS_DENIED",
                resource_type="asset",
                resource_id=machine_id,
                user_id=current_user.id,
                outcome="DENIED",
                metadata={"user_role": current_user.role, "path": request_path},
                commit=True,
            )
            raise DocumentAuthorizationError("Access to the requested machine is denied.")

    stmt = select(Document).order_by(Document.created_at.desc(), Document.id.asc())
    if machine_id is not None:
        stmt = stmt.where(Document.machine_id == machine_id)

    candidates = list(db.scalars(stmt))
    return [
        doc
        for doc in candidates
        if can_access_document_metadata(
            current_user,
            classification=doc.access_level,
            department=doc.department,
            machine_id=doc.machine_id,
        )
    ]


def get_accessible_document(
    db: Session,
    *,
    document_id: uuid.UUID,
    current_user: User,
    request_path: str,
) -> Document | None:
    """Return a single Document if authorized under ADR-008 and machine isolation."""
    document = db.scalar(select(Document).where(Document.id == document_id))
    if document is None:
        return None

    if not can_access_document_metadata(
        current_user,
        classification=document.access_level,
        department=document.department,
        machine_id=document.machine_id,
    ):
        record_audit_event(
            db,
            action="KB_DOCUMENT_ACCESS_DENIED",
            resource_type="document",
            resource_id=str(document_id),
            user_id=current_user.id,
            outcome="DENIED",
            metadata={
                "user_role": current_user.role,
                "machine_id": document.machine_id,
                "department": document.department,
                "access_level": document.access_level,
                "path": request_path,
            },
            commit=True,
        )
        raise DocumentAuthorizationError("Access to the requested document is denied.")

    return document


def _authorize_existing_document_manage(
    db: Session,
    *,
    document_id: uuid.UUID,
    current_user: User,
    request_path: str,
    denied_action: str,
) -> Document | None:
    """Enforce ADR-008 classification, department, and machine isolation on mutating KB actions."""
    document = db.scalar(select(Document).where(Document.id == document_id))
    if document is None:
        return None

    if not can_access_document_metadata(
        current_user,
        classification=document.access_level,
        department=document.department,
        machine_id=document.machine_id,
    ):
        record_audit_event(
            db,
            action=denied_action,
            resource_type="document",
            resource_id=str(document_id),
            user_id=current_user.id,
            outcome="DENIED",
            metadata={
                "user_role": current_user.role,
                "machine_id": document.machine_id,
                "department": document.department,
                "access_level": document.access_level,
                "path": request_path,
            },
            commit=True,
        )
        raise DocumentAuthorizationError(
            "Insufficient permissions for the requested document classification, "
            "department, or machine scope."
        )

    return document


_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"']+")
_POSIX_STORAGE_PATH_RE = re.compile(r"/[^\s\"']*/storage/[^\s\"']+")


def _sanitize_indexing_error(message: str) -> str:
    cleaned = _redact_string(message)
    cleaned = _WINDOWS_PATH_RE.sub("[LOCAL_PATH]", cleaned)
    cleaned = _POSIX_STORAGE_PATH_RE.sub("[LOCAL_PATH]", cleaned)
    collapsed = " ".join(cleaned.split()).strip()
    if not collapsed:
        collapsed = "Document indexing failed safely."
    return collapsed[:495]


def _mark_document_indexing_failed(
    db: Session,
    *,
    doc_id: uuid.UUID,
    user_id: uuid.UUID,
    error_code: str,
    error_type: str,
    error_detail: str,
    request_path: str,
) -> None:
    """Persist FAILED status, true retained chunk_count, sanitized error, and AuditLog."""
    safe_message = _sanitize_indexing_error(error_detail)
    try:
        db.rollback()
        actual_chunks = int(
            db.scalar(
                select(func.count())
                .select_from(DocumentChunk)
                .where(DocumentChunk.document_id == doc_id)
            )
            or 0
        )
        doc_row = db.scalar(select(Document).where(Document.id == doc_id))
        if doc_row is not None:
            doc_row.status = DocumentStatus.FAILED.value
            doc_row.chunk_count = actual_chunks
            doc_row.error_message = safe_message
        record_audit_event(
            db,
            action="KB_DOCUMENT_INDEXING_FAILED",
            resource_type="document",
            resource_id=str(doc_id),
            user_id=user_id,
            outcome="ERROR",
            metadata={
                "error_code": error_code,
                "error_type": error_type,
                "chunk_count_retained": actual_chunks,
                "path": request_path,
            },
            commit=False,
        )
        db.commit()
    except Exception:
        db.rollback()


async def reindex_knowledge_document(
    db: Session,
    *,
    document_id: uuid.UUID,
    current_user: User,
    settings: Settings,
    model_router: ModelRouter,
    storage: LocalDocumentStorage,
    request_path: str,
) -> DocumentIndexResponse | None:
    """Authorize, extract, normalize, chunk, embed locally via Ollama, and store vectors."""
    document = _authorize_existing_document_manage(
        db,
        document_id=document_id,
        current_user=current_user,
        request_path=request_path,
        denied_action="KB_DOCUMENT_REINDEX_DENIED",
    )
    if document is None:
        return None

    doc_id = document.id
    if document.status == DocumentStatus.INDEXING.value:
        record_audit_event(
            db,
            action="KB_DOCUMENT_REINDEX_CONFLICT",
            resource_type="document",
            resource_id=str(doc_id),
            user_id=current_user.id,
            outcome="DENIED",
            metadata={"reason": "already_indexing", "path": request_path},
            commit=True,
        )
        raise DocumentAlreadyIndexingError("Document indexing is already in progress.")

    claim_stmt = (
        update(Document)
        .where(Document.id == doc_id, Document.status != DocumentStatus.INDEXING.value)
        .values(status=DocumentStatus.INDEXING.value, error_message=None)
    )
    claim_result = db.execute(claim_stmt)
    if getattr(claim_result, "rowcount", 1) == 0:
        db.rollback()
        record_audit_event(
            db,
            action="KB_DOCUMENT_REINDEX_CONFLICT",
            resource_type="document",
            resource_id=str(doc_id),
            user_id=current_user.id,
            outcome="DENIED",
            metadata={"reason": "concurrent_indexing_claim", "path": request_path},
            commit=True,
        )
        raise DocumentAlreadyIndexingError("Document indexing is already in progress.")

    document.status = DocumentStatus.INDEXING.value
    document.error_message = None
    record_audit_event(
        db,
        action="KB_DOCUMENT_INDEXING_STARTED",
        resource_type="document",
        resource_id=str(doc_id),
        user_id=current_user.id,
        outcome="SUCCESS",
        metadata={
            "machine_id": document.machine_id,
            "department": document.department,
            "access_level": document.access_level,
            "file_format": document.file_format,
            "path": request_path,
        },
        commit=False,
    )
    db.commit()
    db.refresh(document)

    try:
        raw_bytes = storage.read_bytes(document.storage_key)
        extracted = extract_document_text(raw_bytes, DocumentFormat(document.file_format))
        segments = chunk_extracted_document(
            extracted,
            document=document,
            chunk_size=settings.RAG_CHUNK_SIZE_CHARS,
            chunk_overlap=settings.RAG_CHUNK_OVERLAP_CHARS,
        )
        validated_embeddings = await generate_validated_chunk_embeddings(
            [seg.chunk_text for seg in segments],
            model_router=model_router,
            batch_size=settings.RAG_EMBEDDING_BATCH_SIZE,
            expected_dimension=EMBEDDING_DIMENSION,
        )
    except DocumentExtractionError as exc:
        _mark_document_indexing_failed(
            db,
            doc_id=doc_id,
            user_id=current_user.id,
            error_code=exc.error_code,
            error_type=type(exc).__name__,
            error_detail=exc.detail,
            request_path=request_path,
        )
        raise
    except DocumentChunkingError as exc:
        _mark_document_indexing_failed(
            db,
            doc_id=doc_id,
            user_id=current_user.id,
            error_code=exc.error_code,
            error_type=type(exc).__name__,
            error_detail=exc.detail,
            request_path=request_path,
        )
        raise
    except DocumentEmbeddingError as exc:
        _mark_document_indexing_failed(
            db,
            doc_id=doc_id,
            user_id=current_user.id,
            error_code=exc.error_code,
            error_type=type(exc).__name__,
            error_detail=exc.detail,
            request_path=request_path,
        )
        raise
    except DocumentStorageError as exc:
        _mark_document_indexing_failed(
            db,
            doc_id=doc_id,
            user_id=current_user.id,
            error_code="DOCUMENT_STORAGE_READ_FAILED",
            error_type=type(exc).__name__,
            error_detail="Failed to read stored document binary for local indexing.",
            request_path=request_path,
        )
        raise DocumentPersistenceError(
            "Failed to retrieve stored document binary for indexing."
        ) from exc
    except Exception as exc:
        _mark_document_indexing_failed(
            db,
            doc_id=doc_id,
            user_id=current_user.id,
            error_code="DOCUMENT_INDEXING_ERROR",
            error_type=type(exc).__name__,
            error_detail="Unexpected error while preparing document chunks and embeddings.",
            request_path=request_path,
        )
        raise DocumentPersistenceError("Document indexing failed safely.") from exc

    try:
        db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc_id))
        db.flush()

        chunk_rows = [
            DocumentChunk(
                document_id=doc_id,
                chunk_index=segment.chunk_index,
                chunk_text=segment.chunk_text,
                page_number=segment.page_number,
                embedding=vector,
                machine_id=segment.machine_id,
                machine_type=segment.machine_type,
                department=segment.department,
                version=segment.version,
                access_level=segment.access_level,
                metadata_json=segment.metadata_json,
            )
            for segment, vector in zip(segments, validated_embeddings.vectors, strict=True)
        ]
        db.add_all(chunk_rows)

        doc_row = db.scalar(select(Document).where(Document.id == doc_id))
        if doc_row is None:
            raise DocumentPersistenceError("Document record disappeared during indexing commit.")
        doc_row.status = DocumentStatus.INDEXED.value
        doc_row.chunk_count = len(chunk_rows)
        doc_row.error_message = None

        record_audit_event(
            db,
            action="KB_DOCUMENT_INDEXED",
            resource_type="document",
            resource_id=str(doc_id),
            user_id=current_user.id,
            outcome="SUCCESS",
            metadata={
                "machine_id": doc_row.machine_id,
                "department": doc_row.department,
                "access_level": doc_row.access_level,
                "file_format": doc_row.file_format,
                "chunk_count": len(chunk_rows),
                "embedding_model": validated_embeddings.model,
                "embedding_dimensions": validated_embeddings.dimensions,
                "path": request_path,
            },
            commit=False,
        )
        db.commit()
        db.refresh(doc_row)
    except Exception as exc:
        _mark_document_indexing_failed(
            db,
            doc_id=doc_id,
            user_id=current_user.id,
            error_code="DOCUMENT_CHUNK_PERSISTENCE_FAILED",
            error_type=type(exc).__name__,
            error_detail="Failed to persist indexed chunks and embeddings in PostgreSQL.",
            request_path=request_path,
        )
        raise DocumentPersistenceError(
            "Failed to persist indexed document chunks and embeddings safely."
        ) from exc

    return DocumentIndexResponse(
        id=doc_row.id,
        original_filename=doc_row.original_filename,
        machine_id=doc_row.machine_id,
        status=DocumentStatus(doc_row.status),
        chunk_count=doc_row.chunk_count,
        embedding_model=validated_embeddings.model,
        embedding_dimensions=validated_embeddings.dimensions,
        updated_at=doc_row.updated_at,
    )


def delete_knowledge_document(
    db: Session,
    *,
    document_id: uuid.UUID,
    current_user: User,
    request_path: str,
    storage: LocalDocumentStorage,
) -> DocumentDeleteResponse | None:
    """Delete an authorized document record (and cascaded chunks) plus its local stored binary."""
    document = _authorize_existing_document_manage(
        db,
        document_id=document_id,
        current_user=current_user,
        request_path=request_path,
        denied_action="KB_DOCUMENT_DELETE_DENIED",
    )
    if document is None:
        return None

    doc_id = document.id
    original_filename = document.original_filename
    machine_id = document.machine_id
    storage_key = document.storage_key
    department = document.department
    access_level = document.access_level
    file_format = document.file_format

    try:
        db.delete(document)
        db.flush()
        record_audit_event(
            db,
            action="KB_DOCUMENT_DELETED",
            resource_type="document",
            resource_id=str(doc_id),
            user_id=current_user.id,
            outcome="SUCCESS",
            metadata={
                "user_role": current_user.role,
                "machine_id": machine_id,
                "department": department,
                "access_level": access_level,
                "file_format": file_format,
                "storage_key": storage_key,
                "path": request_path,
            },
            commit=False,
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        _safe_record_failure_audit(
            db,
            action="KB_DOCUMENT_DELETE_FAILED",
            resource_id=str(doc_id),
            user_id=current_user.id,
            error_type=type(exc).__name__,
            request_path=request_path,
        )
        raise DocumentPersistenceError("Failed to delete Knowledge Base document.") from exc

    storage.delete_file(storage_key)
    return DocumentDeleteResponse(
        id=doc_id,
        original_filename=original_filename,
        machine_id=machine_id,
        status="DELETED",
    )
