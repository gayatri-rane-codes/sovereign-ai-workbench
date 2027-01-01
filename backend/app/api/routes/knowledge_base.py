"""RBAC- and machine-scope-protected Knowledge Base document upload and metadata endpoints."""

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException

from app.ai import ModelRouter
from app.ai.router import get_model_router_dep
from app.core.config import Settings, get_settings_dep
from app.core.rbac import Capability, require_capability
from app.db.session import get_db_dep
from app.knowledge_base.chunking import DocumentChunkingError
from app.knowledge_base.embeddings import DocumentEmbeddingError
from app.knowledge_base.extraction import DocumentExtractionError
from app.knowledge_base.retrieval import (
    KnowledgeBaseSearchValidationError,
    search_knowledge_base_chunks,
)
from app.knowledge_base.service import (
    AssetNotFoundError,
    DocumentAlreadyIndexingError,
    DocumentAuthorizationError,
    DocumentPersistenceError,
    DuplicateDocumentError,
    delete_knowledge_document,
    get_accessible_document,
    get_document_storage_dep,
    list_accessible_documents,
    reindex_knowledge_document,
    to_document_response,
    upload_knowledge_document,
)
from app.knowledge_base.storage import LocalDocumentStorage
from app.knowledge_base.validation import DocumentValidationError
from app.models.user import User
from app.schemas.knowledge_base import (
    DocumentDeleteResponse,
    DocumentIndexResponse,
    DocumentListResponse,
    DocumentMetadataInput,
    DocumentResponse,
    SemanticSearchRequest,
    SemanticSearchResponse,
)
from app.services.audit_service import record_audit_event

router = APIRouter(prefix="/api/v1/knowledge-base", tags=["knowledge-base"])

_require_kb_manager = require_capability(Capability.MANAGE_KNOWLEDGE_BASE)
_require_kb_reader = require_capability(Capability.SEARCH_KNOWLEDGE_BASE)

_FORBIDDEN_UPLOAD_FORM_FIELDS = frozenset(
    {
        "id",
        "uploaded_by_user_id",
        "user_id",
        "role",
        "is_admin",
        "status",
        "sha256_checksum",
        "storage_key",
        "asset_id",
        "chunk_count",
        "error_message",
        "created_at",
        "updated_at",
    }
)
_ALLOWED_UPLOAD_FORM_FIELDS = frozenset(
    {"file", "machine_id", "machine_type", "department", "version", "access_level"}
)


def _audit_rejected_form(
    db: Session,
    *,
    current_user: User,
    request_path: str,
    reason: str,
    field_name: str | None = None,
) -> None:
    metadata: dict[str, object] = {"reason": reason, "path": request_path}
    if field_name is not None:
        metadata["field"] = field_name
    record_audit_event(
        db,
        action="KB_DOCUMENT_UPLOAD_REJECTED",
        resource_type="document",
        user_id=current_user.id,
        outcome="DENIED",
        metadata=metadata,
        commit=True,
    )


@router.post(
    "/documents",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_kb_document(
    request: Request,
    current_user: User = Depends(_require_kb_manager),
    db: Session = Depends(get_db_dep),
    settings: Settings = Depends(get_settings_dep),
    storage: LocalDocumentStorage = Depends(get_document_storage_dep),
) -> DocumentResponse:
    """Validate and upload an industrial document to the local Knowledge Base."""
    try:
        form = await request.form()
    except (StarletteHTTPException, MultiPartException) as exc:
        _audit_rejected_form(
            db,
            current_user=current_user,
            request_path=request.url.path,
            reason="malformed_multipart_payload",
        )
        if isinstance(exc, StarletteHTTPException):
            raise
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed multipart form-data upload payload.",
        ) from exc
    try:
        for key in form.keys():
            if key in _FORBIDDEN_UPLOAD_FORM_FIELDS:
                _audit_rejected_form(
                    db,
                    current_user=current_user,
                    request_path=request.url.path,
                    reason="forbidden_server_controlled_field",
                    field_name=key,
                )
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Field '{key}' is server-controlled and cannot be supplied by clients.",
                )
            if key not in _ALLOWED_UPLOAD_FORM_FIELDS:
                _audit_rejected_form(
                    db,
                    current_user=current_user,
                    request_path=request.url.path,
                    reason="unexpected_form_field",
                    field_name=key,
                )
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Unexpected form field '{key}'.",
                )
            if len(form.getlist(key)) > 1:
                _audit_rejected_form(
                    db,
                    current_user=current_user,
                    request_path=request.url.path,
                    reason="duplicate_form_field",
                    field_name=key,
                )
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Duplicate form field '{key}' is not permitted.",
                )

        file_item = form.get("file")
        if not isinstance(file_item, StarletteUploadFile):
            _audit_rejected_form(
                db,
                current_user=current_user,
                request_path=request.url.path,
                reason="missing_file_upload",
                field_name="file",
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Multipart 'file' upload is required.",
            )

        raw_metadata: dict[str, str] = {}
        for meta_key in ("machine_id", "machine_type", "department", "version", "access_level"):
            if meta_key in form:
                value = form.get(meta_key)
                if not isinstance(value, str):
                    _audit_rejected_form(
                        db,
                        current_user=current_user,
                        request_path=request.url.path,
                        reason="non_string_metadata_field",
                        field_name=meta_key,
                    )
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=f"Metadata field '{meta_key}' must be a string.",
                    )
                raw_metadata[meta_key] = value

        try:
            metadata = DocumentMetadataInput.model_validate(raw_metadata)
        except ValidationError as exc:
            _audit_rejected_form(
                db,
                current_user=current_user,
                request_path=request.url.path,
                reason="invalid_document_metadata",
            )
            raise RequestValidationError(exc.errors()) from exc

        try:
            document = await upload_knowledge_document(
                db,
                settings=settings,
                current_user=current_user,
                upload=file_item,
                metadata=metadata,
                request_path=request.url.path,
                storage=storage,
            )
        except AssetNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except DocumentAuthorizationError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        except DocumentValidationError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=exc.detail,
            ) from exc
        except DuplicateDocumentError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except DocumentPersistenceError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc

        return to_document_response(document)
    finally:
        await form.close()


@router.get(
    "/documents",
    response_model=DocumentListResponse,
    status_code=status.HTTP_200_OK,
)
async def list_kb_documents(
    request: Request,
    machine_id: str | None = Query(default=None, min_length=1, max_length=64),
    current_user: User = Depends(_require_kb_reader),
    db: Session = Depends(get_db_dep),
) -> DocumentListResponse:
    """List Knowledge Base documents authorized for the current user."""
    normalized_machine_id = machine_id.strip().upper() if machine_id is not None else None
    try:
        documents = list_accessible_documents(
            db,
            current_user=current_user,
            machine_id=normalized_machine_id,
            request_path=request.url.path,
        )
    except DocumentAuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    items = [to_document_response(doc) for doc in documents]
    return DocumentListResponse(items=items, total=len(items))


@router.get(
    "/documents/{document_id}",
    response_model=DocumentResponse,
    status_code=status.HTTP_200_OK,
)
async def get_kb_document_detail(
    document_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(_require_kb_reader),
    db: Session = Depends(get_db_dep),
) -> DocumentResponse:
    """Return metadata for a single Knowledge Base document if authorized."""
    try:
        document = get_accessible_document(
            db,
            document_id=document_id,
            current_user=current_user,
            request_path=request.url.path,
        )
    except DocumentAuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested Knowledge Base document was not found.",
        )
    return to_document_response(document)


async def _reject_unexpected_mutating_body(
    request: Request,
    db: Session,
    *,
    current_user: User,
    document_id: uuid.UUID,
    audit_action: str,
) -> None:
    raw_body = await request.body()
    if not raw_body.strip():
        return
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        record_audit_event(
            db,
            action=audit_action,
            resource_type="document",
            resource_id=str(document_id),
            user_id=current_user.id,
            outcome="DENIED",
            metadata={"reason": "invalid_request_body", "path": request.url.path},
            commit=True,
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Client-supplied parameters are not accepted for this operation.",
        ) from exc

    if not isinstance(parsed, dict) or parsed:
        record_audit_event(
            db,
            action=audit_action,
            resource_type="document",
            resource_id=str(document_id),
            user_id=current_user.id,
            outcome="DENIED",
            metadata={
                "reason": "forged_or_unexpected_fields",
                "fields": sorted(parsed.keys()) if isinstance(parsed, dict) else ["non_object"],
                "path": request.url.path,
            },
            commit=True,
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Client-supplied role, ownership, machine, classification, or status fields "
            "are not permitted.",
        )


@router.post(
    "/documents/{document_id}/reindex",
    response_model=DocumentIndexResponse,
    status_code=status.HTTP_200_OK,
)
async def reindex_kb_document(
    document_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(_require_kb_manager),
    db: Session = Depends(get_db_dep),
    settings: Settings = Depends(get_settings_dep),
    model_router: ModelRouter = Depends(get_model_router_dep),
    storage: LocalDocumentStorage = Depends(get_document_storage_dep),
) -> DocumentIndexResponse:
    """Extract, normalize, chunk, embed locally via Ollama, and store pgvector chunks."""
    await _reject_unexpected_mutating_body(
        request,
        db,
        current_user=current_user,
        document_id=document_id,
        audit_action="KB_DOCUMENT_REINDEX_REJECTED",
    )
    try:
        indexed = await reindex_knowledge_document(
            db,
            document_id=document_id,
            current_user=current_user,
            settings=settings,
            model_router=model_router,
            storage=storage,
            request_path=request.url.path,
        )
    except DocumentAuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except DocumentAlreadyIndexingError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except (DocumentExtractionError, DocumentChunkingError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.detail,
        ) from exc
    except DocumentEmbeddingError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.detail,
        ) from exc
    except DocumentPersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    if indexed is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested Knowledge Base document was not found.",
        )
    return indexed


@router.delete(
    "/documents/{document_id}",
    response_model=DocumentDeleteResponse,
    status_code=status.HTTP_200_OK,
)
async def delete_kb_document(
    document_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(_require_kb_manager),
    db: Session = Depends(get_db_dep),
    storage: LocalDocumentStorage = Depends(get_document_storage_dep),
) -> DocumentDeleteResponse:
    """Delete an authorized Knowledge Base document record and its local binary file."""
    await _reject_unexpected_mutating_body(
        request,
        db,
        current_user=current_user,
        document_id=document_id,
        audit_action="KB_DOCUMENT_DELETE_REJECTED",
    )
    try:
        deleted = delete_knowledge_document(
            db,
            document_id=document_id,
            current_user=current_user,
            request_path=request.url.path,
            storage=storage,
        )
    except DocumentAuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except DocumentPersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    if deleted is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested Knowledge Base document was not found.",
        )
    return deleted


@router.post(
    "/search",
    response_model=SemanticSearchResponse,
    status_code=status.HTTP_200_OK,
)
async def semantic_search_kb_documents(
    payload: SemanticSearchRequest,
    request: Request,
    current_user: User = Depends(_require_kb_reader),
    db: Session = Depends(get_db_dep),
    model_router: ModelRouter = Depends(get_model_router_dep),
) -> SemanticSearchResponse:
    """Execute permission-aware local pgvector semantic search with deterministic citations."""
    try:
        return await search_knowledge_base_chunks(
            db,
            current_user=current_user,
            model_router=model_router,
            query=payload.query,
            machine_id=payload.machine_id,
            machine_type=payload.machine_type,
            top_k=payload.top_k,
            request_path=request.url.path,
            commit_audit=True,
        )
    except DocumentAuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except KnowledgeBaseSearchValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except DocumentEmbeddingError as exc:
        record_audit_event(
            db,
            action="KB_SEMANTIC_SEARCH_FAILED",
            resource_type="knowledge_base",
            resource_id=payload.machine_id or "AUTHORIZED_SCOPE",
            user_id=current_user.id,
            outcome="ERROR",
            metadata={"error_code": exc.error_code, "path": request.url.path},
            commit=True,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.detail,
        ) from exc
    except DocumentPersistenceError as exc:
        record_audit_event(
            db,
            action="KB_SEMANTIC_SEARCH_FAILED",
            resource_type="knowledge_base",
            resource_id=payload.machine_id or "AUTHORIZED_SCOPE",
            user_id=current_user.id,
            outcome="ERROR",
            metadata={"error_code": "DB_RETRIEVAL_ERROR", "path": request.url.path},
            commit=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
