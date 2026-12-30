"""Knowledge Base upload orchestration, duplicate detection, RBAC checks, and atomic storage."""

import uuid

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.core.config import Settings, get_settings_dep
from app.core.rbac import (
    DocumentClassification,
    can_access_document_metadata,
    get_authorized_machine_ids,
)
from app.knowledge_base.storage import DocumentStorageError, LocalDocumentStorage
from app.knowledge_base.validation import DocumentValidationError, validate_uploaded_document
from app.models.asset import Asset
from app.models.enums import DocumentFormat, DocumentStatus, UserRole
from app.models.knowledge_base import Document
from app.models.user import User
from app.schemas.knowledge_base import (
    DocumentDeleteResponse,
    DocumentMetadataInput,
    DocumentResponse,
)
from app.services.audit_service import record_audit_event


class AssetNotFoundError(LookupError):
    """Raised when an ADMIN references a non-existent industrial asset."""


class DocumentAuthorizationError(PermissionError):
    """Raised when RBAC, machine scope, department, or classification denies KB access."""


class DuplicateDocumentError(ValueError):
    """Raised when an uploaded file matches an existing SHA-256 checksum."""


class DocumentPersistenceError(RuntimeError):
    """Raised when local storage or database persistence fails safely."""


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


def authorize_reindex_knowledge_document(
    db: Session,
    *,
    document_id: uuid.UUID,
    current_user: User,
    request_path: str,
) -> Document | None:
    """Enforce role/scope checks for re-index requests; defer execution to Days 16-17."""
    document = _authorize_existing_document_manage(
        db,
        document_id=document_id,
        current_user=current_user,
        request_path=request_path,
        denied_action="KB_DOCUMENT_REINDEX_DENIED",
    )
    if document is None:
        return None

    record_audit_event(
        db,
        action="KB_DOCUMENT_REINDEX_NOT_IMPLEMENTED",
        resource_type="document",
        resource_id=str(document.id),
        user_id=current_user.id,
        outcome="NOT_IMPLEMENTED",
        metadata={
            "user_role": current_user.role,
            "machine_id": document.machine_id,
            "department": document.department,
            "access_level": document.access_level,
            "path": request_path,
        },
        commit=True,
    )
    return document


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
