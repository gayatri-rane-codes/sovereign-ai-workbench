"""Permission-aware pgvector semantic retrieval and deterministic citation builder."""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session

from app.ai import ModelRouter
from app.core.rbac import (
    ROLE_DOCUMENT_CLASSIFICATIONS,
    DocumentClassification,
    get_authorized_machine_ids,
)
from app.knowledge_base.embeddings import generate_validated_chunk_embeddings
from app.knowledge_base.service import (
    DocumentAuthorizationError,
    DocumentPersistenceError,
)
from app.models.asset import Asset
from app.models.enums import DocumentFormat, DocumentStatus, UserRole
from app.models.knowledge_base import EMBEDDING_DIMENSION, Document, DocumentChunk
from app.models.user import User, UserMachineScope
from app.schemas.knowledge_base import (
    DocumentCitation,
    SemanticSearchHit,
    SemanticSearchResponse,
)
from app.services.audit_service import record_audit_event

DEFAULT_SEARCH_TOP_K = 5
MAX_SEARCH_TOP_K = 20


class KnowledgeBaseSearchValidationError(ValueError):
    """Raised when semantic search query or limit parameters are invalid."""


@dataclass(frozen=True)
class AuthorizedSearchScope:
    """Server-derived authorization predicates resolved exclusively from authenticated User."""

    role: UserRole
    is_admin: bool
    user_department: str
    allowed_classifications: tuple[str, ...]
    authorized_machine_ids: tuple[str, ...] | None


def _resolve_db_authorized_machine_ids(db: Session, current_user: User) -> tuple[str, ...]:
    """Resolve authoritative machine_id assignments from UserMachineScope and Asset in DB."""
    if isinstance(db, Session):
        stmt = (
            select(Asset.asset_id)
            .join(UserMachineScope, UserMachineScope.asset_id == Asset.id)
            .where(UserMachineScope.user_id == current_user.id)
            .order_by(Asset.asset_id.asc())
        )
        return tuple(db.scalars(stmt))
    return tuple(get_authorized_machine_ids(current_user))


def resolve_authorized_search_scope(
    db: Session,
    *,
    current_user: User,
) -> AuthorizedSearchScope:
    """Compute trusted ADR-008 authorization boundaries for a Knowledge Base query."""
    try:
        parsed_role = UserRole(current_user.role)
    except ValueError as exc:
        raise DocumentAuthorizationError("Authenticated user has an unrecognized role.") from exc

    allowed_classes = tuple(
        sorted(cls.value for cls in ROLE_DOCUMENT_CLASSIFICATIONS.get(parsed_role, frozenset()))
    )
    is_admin = parsed_role == UserRole.ADMIN
    user_dept = (current_user.department or "").strip()
    machine_ids = None if is_admin else _resolve_db_authorized_machine_ids(db, current_user)

    return AuthorizedSearchScope(
        role=parsed_role,
        is_admin=is_admin,
        user_department=user_dept,
        allowed_classifications=allowed_classes,
        authorized_machine_ids=machine_ids,
    )


def build_authorized_chunk_search_query(
    *,
    query_embedding: list[float],
    current_user: User,
    scope: AuthorizedSearchScope,
    machine_id: str | None = None,
    machine_type: str | None = None,
    top_k: int = DEFAULT_SEARCH_TOP_K,
) -> Select[tuple[DocumentChunk, Document, Any]]:
    """Build SQLAlchemy pgvector cosine-distance query with ADR-008 predicates in SQL."""
    distance_expr = DocumentChunk.embedding.cosine_distance(query_embedding).label(
        "cosine_distance"
    )

    conditions: list[Any] = [
        Document.status == DocumentStatus.INDEXED.value,
        DocumentChunk.embedding.is_not(None),
    ]

    if not scope.is_admin:
        # Enforce ADR-008 classification ceiling on both Document and DocumentChunk in SQL.
        conditions.append(Document.access_level.in_(scope.allowed_classifications))
        conditions.append(DocumentChunk.access_level.in_(scope.allowed_classifications))

        # Enforce ADR-008 department isolation: PUBLIC cross-department, INTERNAL/CONFIDENTIAL
        # restricted to matching user department.
        conditions.append(
            or_(
                Document.access_level == DocumentClassification.PUBLIC.value,
                and_(
                    Document.access_level.in_(
                        (
                            DocumentClassification.INTERNAL.value,
                            DocumentClassification.CONFIDENTIAL.value,
                        )
                    ),
                    func.btrim(Document.department) == scope.user_department,
                ),
            )
        )
        conditions.append(
            or_(
                DocumentChunk.access_level == DocumentClassification.PUBLIC.value,
                and_(
                    DocumentChunk.access_level.in_(
                        (
                            DocumentClassification.INTERNAL.value,
                            DocumentClassification.CONFIDENTIAL.value,
                        )
                    ),
                    func.btrim(DocumentChunk.department) == scope.user_department,
                ),
            )
        )

        # Enforce ADR-008 machine isolation via server-side SQL join to UserMachineScope.
        authorized_machines_subq = (
            select(Asset.asset_id)
            .join(UserMachineScope, UserMachineScope.asset_id == Asset.id)
            .where(UserMachineScope.user_id == current_user.id)
        )
        conditions.append(Document.machine_id.in_(authorized_machines_subq))
        conditions.append(DocumentChunk.machine_id.in_(authorized_machines_subq))

    if machine_id is not None:
        conditions.append(Document.machine_id == machine_id)
        conditions.append(DocumentChunk.machine_id == machine_id)

    if machine_type is not None:
        conditions.append(Document.machine_type == machine_type)
        conditions.append(DocumentChunk.machine_type == machine_type)

    return (
        select(DocumentChunk, Document, distance_expr)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(*conditions)
        .order_by(
            distance_expr.asc(),
            DocumentChunk.document_id.asc(),
            DocumentChunk.chunk_index.asc(),
        )
        .limit(top_k)
    )


def _build_citation(chunk: DocumentChunk, document: Document) -> DocumentCitation:
    """Build stable, deterministic citation metadata without inventing absent optional fields."""
    return DocumentCitation(
        document_id=document.id,
        chunk_id=chunk.id,
        chunk_index=chunk.chunk_index,
        filename=document.original_filename,
        page_number=chunk.page_number,
        version=chunk.version,
        machine_id=chunk.machine_id,
        machine_type=chunk.machine_type,
        department=chunk.department,
        access_level=DocumentClassification(chunk.access_level),
        file_format=DocumentFormat(document.file_format),
    )


async def search_knowledge_base_chunks(
    db: Session,
    *,
    current_user: User,
    model_router: ModelRouter,
    query: str,
    machine_id: str | None = None,
    machine_type: str | None = None,
    top_k: int = DEFAULT_SEARCH_TOP_K,
    request_path: str = "/api/v1/knowledge-base/search",
    commit_audit: bool = True,
) -> SemanticSearchResponse:
    """Embed query locally and retrieve top-k ADR-008-authorized DocumentChunk matches."""
    if current_user is None or not getattr(current_user, "is_active", False):
        raise DocumentAuthorizationError("Authenticated active user is required for KB search.")

    cleaned_query = " ".join(query.split()).strip()
    if len(cleaned_query) < 2 or len(cleaned_query) > 500:
        raise KnowledgeBaseSearchValidationError(
            "Search query must be between 2 and 500 non-whitespace characters."
        )
    if top_k < 1 or top_k > MAX_SEARCH_TOP_K:
        raise KnowledgeBaseSearchValidationError(f"top_k must be between 1 and {MAX_SEARCH_TOP_K}.")

    normalized_machine_id = machine_id.strip().upper() if machine_id is not None else None
    normalized_machine_type = (
        " ".join(machine_type.split()).strip() if machine_type is not None else None
    )

    scope = resolve_authorized_search_scope(db, current_user=current_user)

    if normalized_machine_id is not None and not scope.is_admin:
        if (
            scope.authorized_machine_ids is None
            or normalized_machine_id not in scope.authorized_machine_ids
        ):
            record_audit_event(
                db,
                action="MACHINE_ACCESS_DENIED",
                resource_type="asset",
                resource_id=normalized_machine_id,
                user_id=current_user.id,
                outcome="DENIED",
                metadata={
                    "user_role": current_user.role,
                    "path": request_path,
                },
                commit=commit_audit,
            )
            raise DocumentAuthorizationError("Access to the requested machine is denied.")

    # Non-admin with zero assigned machines cannot access any machine-bound chunk.
    validated_embeddings = await generate_validated_chunk_embeddings(
        [cleaned_query],
        model_router=model_router,
        batch_size=1,
        expected_dimension=EMBEDDING_DIMENSION,
    )
    query_vector = validated_embeddings.vectors[0]

    rows: list[tuple[DocumentChunk, Document, float]]
    if isinstance(db, Session):
        stmt = build_authorized_chunk_search_query(
            query_embedding=query_vector,
            current_user=current_user,
            scope=scope,
            machine_id=normalized_machine_id,
            machine_type=normalized_machine_type,
            top_k=top_k,
        )
        try:
            db_rows = db.execute(stmt).all()
        except Exception as exc:
            db.rollback()
            raise DocumentPersistenceError(
                "Failed to execute permission-filtered vector retrieval query."
            ) from exc
        rows = [(row[0], row[1], float(row[2])) for row in db_rows]
    elif hasattr(db, "execute_kb_semantic_search"):
        rows = db.execute_kb_semantic_search(  # type: ignore[attr-defined]
            query_embedding=query_vector,
            scope=scope,
            machine_id=normalized_machine_id,
            machine_type=normalized_machine_type,
            top_k=top_k,
        )
    else:
        rows = []

    hits: list[SemanticSearchHit] = []
    for chunk, document, raw_distance in rows:
        distance = max(0.0, min(2.0, float(raw_distance)))
        relevance = round(max(-1.0, min(1.0, 1.0 - distance)), 6)
        hits.append(
            SemanticSearchHit(
                excerpt=chunk.chunk_text,
                relevance_score=relevance,
                cosine_distance=round(distance, 6),
                citation=_build_citation(chunk, document),
            )
        )

    record_audit_event(
        db,
        action="KB_SEMANTIC_SEARCH_EXECUTED",
        resource_type="knowledge_base",
        resource_id=normalized_machine_id or "AUTHORIZED_SCOPE",
        user_id=current_user.id,
        outcome="SUCCESS",
        metadata={
            "user_role": current_user.role,
            "machine_id_filter": normalized_machine_id,
            "machine_type_filter": normalized_machine_type,
            "top_k": top_k,
            "total_results": len(hits),
            "embedding_model": validated_embeddings.model,
            "path": request_path,
        },
        commit=commit_audit,
    )

    return SemanticSearchResponse(
        query=cleaned_query,
        machine_id_filter=normalized_machine_id,
        machine_type_filter=normalized_machine_type,
        top_k=top_k,
        total_results=len(hits),
        embedding_model=validated_embeddings.model,
        embedding_dimensions=validated_embeddings.dimensions,
        results=hits,
    )
