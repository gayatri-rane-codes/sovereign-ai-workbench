"""Comprehensive unit and isolated ASGI API/RBAC/security tests for Day 15 KB upload."""

import io
import json
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio.to_thread
import docx
import pytest
from pypdf import PdfWriter
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql.dml import Delete, Update

from app.ai import (
    AITaskType,
    EmbeddingProvider,
    EmbeddingRequest,
    EmbeddingResponse,
    ModelRoute,
    ModelRouter,
    ProviderConnectionError,
    ProviderHealthStatus,
)
from app.ai.router import get_model_router_dep
from app.core.config import Settings
from app.core.rbac import DocumentClassification
from app.core.security import create_access_token, hash_password
from app.db.seed import INITIAL_ASSET_IDS
from app.db.session import get_db_dep
from app.knowledge_base import (
    DocumentStorageError,
    LocalDocumentStorage,
    get_document_storage_dep,
)
from app.main import create_app
from app.models.asset import Asset
from app.models.enums import DocumentFormat, DocumentStatus, UserRole
from app.models.knowledge_base import EMBEDDING_DIMENSION, Document, DocumentChunk
from app.models.operations import AuditLog
from app.models.user import User, UserMachineScope
from tests.test_auth_api import _drive_coro


class _DeterministicTestEmbeddingProvider(EmbeddingProvider):
    provider_name = "ollama-test-local"

    def __init__(self, *, reachable: bool = True, fail_embed: bool = False) -> None:
        self._reachable = reachable
        self._fail_embed = fail_embed

    async def health_check(self) -> ProviderHealthStatus:
        return ProviderHealthStatus(
            provider=self.provider_name,
            reachable=self._reachable,
            installed_models=["nomic-embed-text:latest"] if self._reachable else [],
            detail="OK" if self._reachable else "Offline",
        )

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        if self._fail_embed:
            raise ProviderConnectionError("Simulated Ollama outage", provider=self.provider_name)
        vectors = [[0.005] * EMBEDDING_DIMENSION for _ in request.texts]
        return EmbeddingResponse(
            provider=self.provider_name,
            model=request.model or "nomic-embed-text",
            embeddings=vectors,
            dimensions=EMBEDDING_DIMENSION,
        )


def _make_fake_embed_router(*, reachable: bool = True, fail_embed: bool = False) -> ModelRouter:
    provider = _DeterministicTestEmbeddingProvider(reachable=reachable, fail_embed=fail_embed)
    return ModelRouter(
        text_providers={},
        embedding_providers={provider.provider_name: provider},
        routes={
            AITaskType.EMBEDDING: ModelRoute(
                task=AITaskType.EMBEDDING,
                provider_name=provider.provider_name,
                model_name="nomic-embed-text",
                modality="embedding",
            )
        },
    )


def _build_valid_pdf_bytes(text_marker: str = "Sovereign Workbench Test") -> bytes:
    """Create a minimal valid single-page PDF in memory."""
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_metadata({"/Title": text_marker})
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _build_valid_docx_bytes(paragraph: str = "Spindle calibration SOP step 1.") -> bytes:
    """Create a minimal valid DOCX document in memory."""
    doc = docx.Document()
    doc.add_paragraph(paragraph)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _encode_multipart_formdata(
    *,
    fields: dict[str, str] | list[tuple[str, str]],
    files: dict[str, tuple[str, bytes, str]] | None = None,
    boundary: str = "----SovereignKBTestBoundary7d9f2a",
) -> tuple[bytes, str]:
    """Encode multipart/form-data payload purely in memory for ASGI testing."""
    parts: list[bytes] = []
    field_items = list(fields.items()) if isinstance(fields, dict) else fields
    for name, value in field_items:
        parts.append(f"--{boundary}\r\n".encode())
        parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        parts.append(value.encode())
        parts.append(b"\r\n")

    for field_name, (filename, content, content_type) in (files or {}).items():
        parts.append(f"--{boundary}\r\n".encode())
        disposition = (
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        )
        parts.append(disposition.encode())
        parts.append(f"Content-Type: {content_type}\r\n\r\n".encode())
        parts.append(content)
        parts.append(b"\r\n")

    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _asgi_bytes_request(
    application: Any,
    method: str,
    path: str,
    *,
    raw_body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    """Run one ASGI HTTP call synchronously without sockets (Windows sandbox-safe)."""
    req_headers: list[tuple[bytes, bytes]] = []
    for key, val in (headers or {}).items():
        req_headers.append((key.lower().encode("ascii"), val.encode("ascii")))

    messages: list[dict[str, Any]] = []
    sent_body = False

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    path_only, _, query_str = path.partition("?")
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path_only,
        "raw_path": path_only.encode("ascii"),
        "query_string": query_str.encode("ascii"),
        "root_path": "",
        "headers": req_headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }

    async def _inline_run_sync(func: Any, *args: Any, **_kwargs: Any) -> Any:
        return func(*args)

    orig_run_sync = anyio.to_thread.run_sync
    anyio.to_thread.run_sync = _inline_run_sync  # type: ignore[assignment]
    try:
        _drive_coro(application(scope, receive, send))
    finally:
        anyio.to_thread.run_sync = orig_run_sync  # type: ignore[assignment]

    start_msg = next(msg for msg in messages if msg["type"] == "http.response.start")
    body_bytes = b"".join(
        msg.get("body", b"") for msg in messages if msg["type"] == "http.response.body"
    )
    decoded_body: Any = None
    if body_bytes:
        try:
            decoded_body = json.loads(body_bytes.decode("utf-8"))
        except json.JSONDecodeError:
            decoded_body = body_bytes.decode("utf-8", errors="replace")
    return int(start_msg["status"]), decoded_body


class _KBTestStore:
    def __init__(self) -> None:
        now = datetime.now(tz=UTC)
        self.users: dict[uuid.UUID, User] = {}
        self.assets: dict[str, Asset] = {
            code: Asset(
                id=uuid.uuid4(),
                asset_id=code,
                is_simulated=True,
                created_at=now,
                updated_at=now,
            )
            for code in INITIAL_ASSET_IDS
        }
        self.scopes: list[UserMachineScope] = []
        self.documents: list[Document] = []
        self.chunks: list[DocumentChunk] = []
        self.audit_logs: list[AuditLog] = []


class _FakeExecuteResult:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class _KBFakeSession:
    def __init__(self, store: _KBTestStore) -> None:
        self.store = store
        self._pending: list[Any] = []
        self._flushed: list[Any] = []
        self._pending_deletes: list[Any] = []
        self._pending_chunk_deletes_doc_id: uuid.UUID | None = None

    def add(self, obj: Any) -> None:
        now = datetime.now(tz=UTC)
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        self._pending.append(obj)

    def add_all(self, objs: list[Any]) -> None:
        for obj in objs:
            self.add(obj)

    def delete(self, obj: Any) -> None:
        self._pending_deletes.append(obj)

    def refresh(self, _obj: Any) -> None:
        pass

    def execute(self, stmt: Any) -> _FakeExecuteResult:
        compiled = stmt.compile()
        params = compiled.params
        if isinstance(stmt, Update):
            doc_id = next((v for v in params.values() if isinstance(v, uuid.UUID)), None)
            target = next((d for d in self.store.documents if d.id == doc_id), None)
            if target is None or target.status == DocumentStatus.INDEXING.value:
                return _FakeExecuteResult(rowcount=0)
            target.status = DocumentStatus.INDEXING.value
            target.error_message = None
            return _FakeExecuteResult(rowcount=1)
        if isinstance(stmt, Delete):
            doc_id = next((v for v in params.values() if isinstance(v, uuid.UUID)), None)
            self._pending_chunk_deletes_doc_id = doc_id
            return _FakeExecuteResult(
                rowcount=sum(1 for c in self.store.chunks if c.document_id == doc_id)
            )
        return _FakeExecuteResult(rowcount=0)

    def flush(self) -> None:
        for obj in self._pending:
            if isinstance(obj, Document):
                existing_docs = self.store.documents + [
                    item for item in self._flushed if isinstance(item, Document)
                ]
                if any(d.sha256_checksum == obj.sha256_checksum for d in existing_docs):
                    raise IntegrityError("duplicate sha256", params=None, orig=Exception("unique"))
            elif isinstance(obj, DocumentChunk):
                stored_chunks = [
                    c
                    for c in self.store.chunks
                    if c.document_id != self._pending_chunk_deletes_doc_id
                ]
                existing_chunks = stored_chunks + [
                    item for item in self._flushed if isinstance(item, DocumentChunk)
                ]
                if any(
                    c.document_id == obj.document_id and c.chunk_index == obj.chunk_index
                    for c in existing_chunks
                ):
                    raise IntegrityError("duplicate chunk", params=None, orig=Exception("unique"))
            self._flushed.append(obj)
        self._pending.clear()

    def commit(self) -> None:
        self.flush()
        if self._pending_chunk_deletes_doc_id is not None:
            target_id = self._pending_chunk_deletes_doc_id
            self.store.chunks = [c for c in self.store.chunks if c.document_id != target_id]
            self._pending_chunk_deletes_doc_id = None
        for obj in self._pending_deletes:
            if isinstance(obj, Document) and obj in self.store.documents:
                self.store.documents.remove(obj)
                self.store.chunks = [c for c in self.store.chunks if c.document_id != obj.id]
        self._pending_deletes.clear()
        for obj in self._flushed:
            if isinstance(obj, User):
                self.store.users[obj.id] = obj
            elif isinstance(obj, UserMachineScope):
                obj.asset = next(
                    (a for a in self.store.assets.values() if a.id == obj.asset_id), None
                )
                if obj not in self.store.scopes:
                    self.store.scopes.append(obj)
            elif isinstance(obj, Document):
                if obj not in self.store.documents:
                    self.store.documents.append(obj)
            elif isinstance(obj, DocumentChunk):
                if obj not in self.store.chunks:
                    self.store.chunks.append(obj)
            elif isinstance(obj, AuditLog):
                if obj not in self.store.audit_logs:
                    self.store.audit_logs.append(obj)
        self._flushed.clear()
        for user in self.store.users.values():
            user.machine_scopes = [s for s in self.store.scopes if s.user_id == user.id]

    def rollback(self) -> None:
        self._pending.clear()
        self._flushed.clear()
        self._pending_deletes.clear()
        self._pending_chunk_deletes_doc_id = None

    def close(self) -> None:
        pass

    def scalar(self, stmt: Any) -> Any:
        compiled = stmt.compile()
        sql = str(compiled)
        params = compiled.params

        if "count(*)" in sql.lower() and "FROM document_chunks" in sql:
            doc_id = next((v for v in params.values() if isinstance(v, uuid.UUID)), None)
            return sum(1 for c in self.store.chunks if c.document_id == doc_id)

        if "FROM assets" in sql:
            for val in params.values():
                if val in self.store.assets:
                    return self.store.assets[val]
            return None

        if "FROM users" in sql:
            target_id = next(iter(params.values()))
            user = self.store.users.get(target_id)
            if user is not None:
                user.machine_scopes = [s for s in self.store.scopes if s.user_id == user.id]
            return user

        if "FROM documents" in sql:
            if "WHERE documents.sha256_checksum" in sql:
                checksum = next(iter(params.values()))
                return next(
                    (d for d in self.store.documents if d.sha256_checksum == checksum),
                    None,
                )
            if "WHERE documents.id" in sql:
                doc_id = next(iter(params.values()))
                return next((d for d in self.store.documents if d.id == doc_id), None)

        return None

    def scalars(self, stmt: Any) -> list[Any]:
        compiled = stmt.compile()
        sql = str(compiled)
        params = compiled.params
        if "FROM documents" in sql:
            docs = list(self.store.documents)
            if "WHERE documents.machine_id" in sql and params:
                machine_id = next(iter(params.values()))
                docs = [d for d in docs if d.machine_id == machine_id]
            return sorted(docs, key=lambda d: (d.created_at, str(d.id)), reverse=True)
        return []

    def execute_kb_semantic_search(
        self,
        *,
        query_embedding: list[float],
        scope: Any,
        machine_id: str | None,
        machine_type: str | None,
        top_k: int,
    ) -> list[tuple[DocumentChunk, Document, float]]:
        """In-memory pgvector cosine-distance & ADR-008 SQL-filter emulator for ASGI tests."""
        import math

        docs_by_id = {d.id: d for d in self.store.documents}

        def _cosine_distance(a: list[float], b: list[float]) -> float:
            dot = sum(x * y for x, y in zip(a, b, strict=True))
            na = math.sqrt(sum(x * x for x in a))
            nb = math.sqrt(sum(y * y for y in b))
            if na <= 0.0 or nb <= 0.0:
                return 1.0
            return max(0.0, min(2.0, 1.0 - (dot / (na * nb))))

        matches: list[tuple[DocumentChunk, Document, float]] = []
        for chunk in self.store.chunks:
            doc = docs_by_id.get(chunk.document_id)
            if doc is None or doc.status != DocumentStatus.INDEXED.value or chunk.embedding is None:
                continue
            if not scope.is_admin:
                if doc.access_level not in scope.allowed_classifications:
                    continue
                if doc.access_level in {"INTERNAL", "CONFIDENTIAL"}:
                    if doc.department.strip() != scope.user_department:
                        continue
                if scope.authorized_machine_ids is None or (
                    doc.machine_id not in scope.authorized_machine_ids
                ):
                    continue
            if machine_id is not None and doc.machine_id != machine_id:
                continue
            if machine_type is not None and doc.machine_type != machine_type:
                continue
            dist = _cosine_distance(query_embedding, chunk.embedding)
            matches.append((chunk, doc, dist))

        matches.sort(key=lambda item: (item[2], str(item[1].id), item[0].chunk_index))
        return matches[:top_k]


def _seed_actor(
    store: _KBTestStore,
    *,
    role: UserRole,
    department: str = "Machining",
    machine_codes: list[str] | None = None,
) -> tuple[User, str]:
    user = User(
        id=uuid.uuid4(),
        name=f"KB {role.value}",
        email=f"kb.{role.value.lower()}.{uuid.uuid4().hex[:6]}@plant.local",
        department=department,
        role=role.value,
        hashed_password=hash_password("StrongPassword!123"),
        is_active=True,
    )
    store.users[user.id] = user
    for code in machine_codes or []:
        asset = store.assets[code]
        scope = UserMachineScope(
            id=uuid.uuid4(),
            user_id=user.id,
            asset_id=asset.id,
            created_at=datetime.now(tz=UTC),
        )
        scope.asset = asset
        store.scopes.append(scope)
    user.machine_scopes = [s for s in store.scopes if s.user_id == user.id]
    settings = Settings()
    token, _ = create_access_token(
        subject=str(user.id),
        role=user.role,
        settings=settings,
    )
    return user, token


def _build_kb_test_app(
    store: _KBTestStore,
    storage_dir: Path,
    *,
    max_upload_size_mb: int = 25,
    session_override: Any | None = None,
    storage_override: LocalDocumentStorage | None = None,
    model_router_override: ModelRouter | None = None,
) -> Any:
    settings = Settings(
        DOCUMENT_STORAGE_PATH=str(storage_dir),
        MAX_UPLOAD_SIZE_MB=max_upload_size_mb,
    )
    app = create_app(settings_override=settings)
    session = session_override or _KBFakeSession(store)
    resolved_storage = storage_override or LocalDocumentStorage(storage_dir)
    resolved_router = model_router_override or _make_fake_embed_router()

    async def _override_db() -> Any:
        return session

    async def _override_storage() -> LocalDocumentStorage:
        return resolved_storage

    async def _override_router() -> ModelRouter:
        return resolved_router

    app.dependency_overrides[get_db_dep] = _override_db
    app.dependency_overrides[get_document_storage_dep] = _override_storage
    app.dependency_overrides[get_model_router_dep] = _override_router
    return app


def test_upload_all_five_supported_formats_succeeds_and_audits(tmp_path: Path) -> None:
    """ENGINEER uploads valid PDF, DOCX, TXT, MD, and CSV files cleanly to local storage."""
    store = _KBTestStore()
    engineer, token = _seed_actor(
        store,
        role=UserRole.ENGINEER,
        department="Machining",
        machine_codes=["CNC-001"],
    )
    storage_dir = tmp_path / "kb_docs"
    app = _build_kb_test_app(store, storage_dir)

    valid_samples: list[tuple[str, bytes, str, DocumentFormat, str]] = [
        (
            "cnc001_spindle_manual.pdf",
            _build_valid_pdf_bytes(),
            "application/pdf",
            DocumentFormat.PDF,
            "1.0",
        ),
        (
            "cnc001_sop.docx",
            _build_valid_docx_bytes(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            DocumentFormat.DOCX,
            "1.1",
        ),
        (
            "cnc001_notes.txt",
            b"Inspect spindle lubrication pressure before high-RPM cycles.\n",
            "text/plain",
            DocumentFormat.TXT,
            "1.2",
        ),
        (
            "cnc001_troubleshooting.md",
            b"# Vibration SOP\n\nCheck bearing mount bolts and alignment.\n",
            "text/markdown",
            DocumentFormat.MD,
            "2.0",
        ),
        (
            "cnc001_limits.csv",
            b"sensor,warning_threshold,critical_threshold\ntemperature,78.0,92.0\n",
            "text/csv",
            DocumentFormat.CSV,
            "2.1",
        ),
    ]

    for filename, raw_bytes, mime_type, expected_fmt, version in valid_samples:
        body, content_type = _encode_multipart_formdata(
            fields={
                "machine_id": "CNC-001",
                "machine_type": "CNC Milling Machine",
                "department": "Machining",
                "version": version,
                "access_level": DocumentClassification.CONFIDENTIAL.value,
            },
            files={"file": (filename, raw_bytes, mime_type)},
        )
        status_code, payload = _asgi_bytes_request(
            app,
            "POST",
            "/api/v1/knowledge-base/documents",
            raw_body=body,
            headers={"Authorization": f"Bearer {token}", "Content-Type": content_type},
        )
        assert status_code == 201, payload
        assert payload["original_filename"] == filename
        assert payload["file_format"] == expected_fmt.value
        assert payload["mime_type"] == mime_type
        assert payload["file_size_bytes"] == len(raw_bytes)
        assert payload["machine_id"] == "CNC-001"
        assert payload["department"] == "Machining"
        assert payload["access_level"] == "CONFIDENTIAL"
        assert payload["uploaded_by_user_id"] == str(engineer.id)
        assert payload["status"] == DocumentStatus.UPLOADED.value
        assert payload["chunk_count"] == 0
        serialized = json.dumps(payload)
        assert str(tmp_path) not in serialized
        assert (storage_dir / payload["storage_key"]).read_bytes() == raw_bytes

    assert len(store.documents) == 5
    uploaded_audits = [a for a in store.audit_logs if a.action == "KB_DOCUMENT_UPLOADED"]
    assert len(uploaded_audits) == 5
    assert all(a.outcome == "SUCCESS" for a in uploaded_audits)


def test_rbac_and_adr008_authorization_enforcement(tmp_path: Path) -> None:
    """Reject unauthenticated, VIEWER, out-of-scope machine, wrong dept, and RESTRICTED uploads."""
    store = _KBTestStore()
    storage_dir = tmp_path / "kb_docs"
    app = _build_kb_test_app(store, storage_dir)

    _, viewer_token = _seed_actor(
        store, role=UserRole.VIEWER, department="Machining", machine_codes=["CNC-001"]
    )
    _, engineer_token = _seed_actor(
        store, role=UserRole.ENGINEER, department="Machining", machine_codes=["CNC-001"]
    )
    _, admin_token = _seed_actor(store, role=UserRole.ADMIN, department="Operations")

    body, ctype = _encode_multipart_formdata(
        fields={
            "machine_id": "CNC-001",
            "machine_type": "CNC",
            "department": "Machining",
            "version": "1.0",
            "access_level": "INTERNAL",
        },
        files={"file": ("note.txt", b"Checklist line\n", "text/plain")},
    )

    # 1. Unauthenticated -> 401
    code, _ = _asgi_bytes_request(
        app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body,
        headers={"Content-Type": ctype},
    )
    assert code == 401

    # 2. VIEWER -> 403
    code, _ = _asgi_bytes_request(
        app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body,
        headers={"Authorization": f"Bearer {viewer_token}", "Content-Type": ctype},
    )
    assert code == 403

    # 3. ENGINEER unassigned machine PRESS-001 -> 403
    body_unscoped, ctype_unscoped = _encode_multipart_formdata(
        fields={
            "machine_id": "PRESS-001",
            "machine_type": "Hydraulic Press",
            "department": "Machining",
            "version": "1.0",
            "access_level": "INTERNAL",
        },
        files={"file": ("press.txt", b"Press calibration\n", "text/plain")},
    )
    code, _ = _asgi_bytes_request(
        app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body_unscoped,
        headers={"Authorization": f"Bearer {engineer_token}", "Content-Type": ctype_unscoped},
    )
    assert code == 403

    # 4. ENGINEER RESTRICTED classification -> 403
    body_restricted, ctype_restricted = _encode_multipart_formdata(
        fields={
            "machine_id": "CNC-001",
            "machine_type": "CNC",
            "department": "Machining",
            "version": "1.0",
            "access_level": "RESTRICTED",
        },
        files={"file": ("secret.txt", b"Restricted data\n", "text/plain")},
    )
    code, _ = _asgi_bytes_request(
        app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body_restricted,
        headers={"Authorization": f"Bearer {engineer_token}", "Content-Type": ctype_restricted},
    )
    assert code == 403

    # 5. ENGINEER cross-department CONFIDENTIAL -> 403
    body_wrong_dept, ctype_wrong_dept = _encode_multipart_formdata(
        fields={
            "machine_id": "CNC-001",
            "machine_type": "CNC",
            "department": "Quality",
            "version": "1.0",
            "access_level": "CONFIDENTIAL",
        },
        files={"file": ("quality.txt", b"Quality secret\n", "text/plain")},
    )
    code, _ = _asgi_bytes_request(
        app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body_wrong_dept,
        headers={"Authorization": f"Bearer {engineer_token}", "Content-Type": ctype_wrong_dept},
    )
    assert code == 403
    assert len(store.documents) == 0
    assert not storage_dir.exists()

    # 6. ADMIN unknown asset -> 404
    body_missing_asset, ctype_missing_asset = _encode_multipart_formdata(
        fields={
            "machine_id": "CNC-999",
            "machine_type": "CNC",
            "department": "Operations",
            "version": "1.0",
            "access_level": "RESTRICTED",
        },
        files={"file": ("admin.txt", b"Admin doc\n", "text/plain")},
    )
    code, _ = _asgi_bytes_request(
        app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body_missing_asset,
        headers={"Authorization": f"Bearer {admin_token}", "Content-Type": ctype_missing_asset},
    )
    assert code == 404

    # 7. ADMIN valid RESTRICTED upload -> 201
    code, payload = _asgi_bytes_request(
        app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body_restricted,
        headers={"Authorization": f"Bearer {admin_token}", "Content-Type": ctype_restricted},
    )
    assert code == 201
    assert payload["access_level"] == "RESTRICTED"


def test_validation_rejects_malicious_malformed_oversized_and_forged_uploads(
    tmp_path: Path,
) -> None:
    """Reject unsafe filenames, bad extensions/MIMEs, corrupted bodies, and forged fields."""
    store = _KBTestStore()
    storage_dir = tmp_path / "kb_docs"
    app = _build_kb_test_app(store, storage_dir, max_upload_size_mb=1)
    _, admin_token = _seed_actor(store, role=UserRole.ADMIN, department="Operations")
    headers_base = {"Authorization": f"Bearer {admin_token}"}

    bad_docx_zip = io.BytesIO()
    with zipfile.ZipFile(bad_docx_zip, "w") as zf:
        zf.writestr("not_word.xml", "<broken/>")

    cases: list[tuple[str, dict[str, str], tuple[str, bytes, str], int]] = [
        # Unsafe filenames
        (
            "traversal_posix",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            ("../evil.txt", b"ok\n", "text/plain"),
            400,
        ),
        (
            "traversal_windows",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            ("..\\evil.txt", b"ok\n", "text/plain"),
            400,
        ),
        (
            "hidden_dotfile",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            (".env.txt", b"ok\n", "text/plain"),
            400,
        ),
        # Unsupported format / MIME
        (
            "bad_ext",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            ("payload.exe", b"MZ", "application/octet-stream"),
            415,
        ),
        (
            "mime_mismatch",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            ("manual.pdf", b"%PDF-1.4", "text/plain"),
            415,
        ),
        # Empty & oversized
        (
            "empty_file",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            ("empty.txt", b"", "text/plain"),
            400,
        ),
        (
            "oversized_file",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            ("huge.txt", b"A" * (1024 * 1024 + 5), "text/plain"),
            413,
        ),
        # Malformed bodies
        (
            "fake_pdf",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            ("bad.pdf", b"not-a-pdf", "application/pdf"),
            400,
        ),
        (
            "fake_docx",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            (
                "bad.docx",
                bad_docx_zip.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
            400,
        ),
        (
            "non_utf8_txt",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            ("bad.txt", b"\xff\xfe\x80", "text/plain"),
            400,
        ),
        (
            "empty_csv",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            ("blank.csv", b"  , \n , ", "text/csv"),
            400,
        ),
        # Invalid metadata & forged fields
        (
            "missing_department",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "version": "1.0",
                "access_level": "PUBLIC",
            },
            ("ok.txt", b"Valid text\n", "text/plain"),
            422,
        ),
        (
            "blank_version",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "   ",
                "access_level": "PUBLIC",
            },
            ("ok.txt", b"Valid text\n", "text/plain"),
            422,
        ),
        (
            "invalid_access_level",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "TOP_SECRET",
            },
            ("ok.txt", b"Valid text\n", "text/plain"),
            422,
        ),
        (
            "forged_status",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
                "status": "INDEXED",
            },
            ("ok.txt", b"Valid text\n", "text/plain"),
            422,
        ),
        (
            "forged_uploader",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
                "uploaded_by_user_id": str(uuid.uuid4()),
            },
            ("ok.txt", b"Valid text\n", "text/plain"),
            422,
        ),
        (
            "forged_checksum_key_asset_role",
            {
                "machine_id": "CNC-001",
                "machine_type": "CNC",
                "department": "Operations",
                "version": "1.0",
                "access_level": "PUBLIC",
                "sha256_checksum": "0" * 64,
                "storage_key": "fake.txt",
                "asset_id": str(uuid.uuid4()),
                "role": "ADMIN",
            },
            ("ok.txt", b"Valid text\n", "text/plain"),
            422,
        ),
    ]

    for label, fields, file_tuple, expected_status in cases:
        body, ctype = _encode_multipart_formdata(fields=fields, files={"file": file_tuple})
        code, resp = _asgi_bytes_request(
            app,
            "POST",
            "/api/v1/knowledge-base/documents",
            raw_body=body,
            headers={**headers_base, "Content-Type": ctype},
        )
        assert code == expected_status, f"{label}: got {code} payload={resp}"

    assert len(store.documents) == 0
    assert not storage_dir.exists() or list(storage_dir.iterdir()) == []


def test_duplicate_checksum_rejected_and_failures_leave_zero_orphans(
    tmp_path: Path,
) -> None:
    """Duplicate SHA-256 returns 409; storage/DB failures roll back cleanly with zero orphans."""
    store = _KBTestStore()
    storage_dir = tmp_path / "kb_docs"
    _, engineer_token = _seed_actor(
        store,
        role=UserRole.ENGINEER,
        department="Machining",
        machine_codes=["CNC-001"],
    )

    # 1. Duplicate upload -> 409
    app = _build_kb_test_app(store, storage_dir)
    body, ctype = _encode_multipart_formdata(
        fields={
            "machine_id": "CNC-001",
            "machine_type": "CNC",
            "department": "Machining",
            "version": "1.0",
            "access_level": "INTERNAL",
        },
        files={"file": ("dup.txt", b"Unique spindle diagnostic guide.\n", "text/plain")},
    )
    code1, _ = _asgi_bytes_request(
        app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body,
        headers={"Authorization": f"Bearer {engineer_token}", "Content-Type": ctype},
    )
    assert code1 == 201
    initial_files = list(storage_dir.iterdir())
    assert len(initial_files) == 1

    code2, _ = _asgi_bytes_request(
        app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body,
        headers={"Authorization": f"Bearer {engineer_token}", "Content-Type": ctype},
    )
    assert code2 == 409
    assert list(storage_dir.iterdir()) == initial_files
    assert any(a.action == "KB_DOCUMENT_DUPLICATE_REJECTED" for a in store.audit_logs)

    # 2. Storage write failure -> 500, no host path leakage, no second DB row
    class _FailingStorage(LocalDocumentStorage):
        def save_bytes(self, *, storage_key: str, raw_bytes: bytes) -> None:
            raise DocumentStorageError("Simulated disk full error at C:\\secret\\path")

    fail_storage_app = _build_kb_test_app(
        store, storage_dir, storage_override=_FailingStorage(storage_dir)
    )
    body2, ctype2 = _encode_multipart_formdata(
        fields={
            "machine_id": "CNC-001",
            "machine_type": "CNC",
            "department": "Machining",
            "version": "1.0",
            "access_level": "INTERNAL",
        },
        files={"file": ("disk_fail.txt", b"Storage error content\n", "text/plain")},
    )
    code3, err_payload = _asgi_bytes_request(
        fail_storage_app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body2,
        headers={"Authorization": f"Bearer {engineer_token}", "Content-Type": ctype2},
    )
    assert code3 == 500
    assert "C:\\secret" not in json.dumps(err_payload)
    assert len(store.documents) == 1

    # 3. DB commit failure AFTER file write -> 500 AND newly written file deleted (zero orphans)
    class _FailingCommitSession(_KBFakeSession):
        def __init__(self, test_store: _KBTestStore) -> None:
            super().__init__(test_store)
            self._armed = True

        def commit(self) -> None:
            # First commit corresponds to Document + AuditLog persistence transaction.
            if self._armed:
                self._armed = False
                raise RuntimeError("Simulated DB commit outage postgresql://user:pass@db/x")
            super().commit()

    failing_db_app = _build_kb_test_app(
        store, storage_dir, session_override=_FailingCommitSession(store)
    )
    body3, ctype3 = _encode_multipart_formdata(
        fields={
            "machine_id": "CNC-001",
            "machine_type": "CNC",
            "department": "Machining",
            "version": "1.0",
            "access_level": "INTERNAL",
        },
        files={"file": ("db_fail.txt", b"DB commit rollback content\n", "text/plain")},
    )
    code4, db_err_payload = _asgi_bytes_request(
        failing_db_app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body3,
        headers={"Authorization": f"Bearer {engineer_token}", "Content-Type": ctype3},
    )
    assert code4 == 500
    assert "postgresql://" not in json.dumps(db_err_payload)
    assert len(store.documents) == 1
    assert list(storage_dir.iterdir()) == initial_files


def test_list_and_get_document_enforce_adr008_and_machine_isolation(tmp_path: Path) -> None:
    """READ endpoints filter by ADR-008 classification/department/machine scope cleanly."""
    store = _KBTestStore()
    storage_dir = tmp_path / "kb_docs"
    app = _build_kb_test_app(store, storage_dir)

    _, admin_token = _seed_actor(store, role=UserRole.ADMIN, department="Operations")
    _, viewer_token = _seed_actor(
        store, role=UserRole.VIEWER, department="Machining", machine_codes=["CNC-001"]
    )
    _, engineer_token = _seed_actor(
        store, role=UserRole.ENGINEER, department="Machining", machine_codes=["CNC-001"]
    )

    uploads = [
        ("CNC-001", "Machining", "PUBLIC", "pub_cnc1.txt", b"public cnc1\n"),
        ("CNC-001", "Machining", "INTERNAL", "int_mach.txt", b"internal machining\n"),
        ("CNC-001", "Quality", "INTERNAL", "int_qual.txt", b"internal quality\n"),
        ("CNC-001", "Machining", "CONFIDENTIAL", "conf_mach.txt", b"confidential machining\n"),
        ("CNC-001", "Machining", "RESTRICTED", "rest_mach.txt", b"restricted admin only\n"),
        ("PRESS-001", "Machining", "PUBLIC", "pub_press1.txt", b"public press1\n"),
    ]
    created_by_name: dict[str, str] = {}
    for mid, dept, level, fname, raw in uploads:
        body, ctype = _encode_multipart_formdata(
            fields={
                "machine_id": mid,
                "machine_type": "Industrial Asset",
                "department": dept,
                "version": "1.0",
                "access_level": level,
            },
            files={"file": (fname, raw, "text/plain")},
        )
        code, doc_resp = _asgi_bytes_request(
            app,
            "POST",
            "/api/v1/knowledge-base/documents",
            raw_body=body,
            headers={"Authorization": f"Bearer {admin_token}", "Content-Type": ctype},
        )
        assert code == 201
        created_by_name[fname] = doc_resp["id"]

    # VIEWER sees only CNC-001 PUBLIC + CNC-001 INTERNAL (Machining)
    v_code, v_list = _asgi_bytes_request(
        app,
        "GET",
        "/api/v1/knowledge-base/documents",
        headers={"Authorization": f"Bearer {viewer_token}"},
    )
    assert v_code == 200
    assert {item["original_filename"] for item in v_list["items"]} == {
        "pub_cnc1.txt",
        "int_mach.txt",
    }

    # ENGINEER sees CNC-001 PUBLIC + INTERNAL (Machining) + CONFIDENTIAL (Machining)
    e_code, e_list = _asgi_bytes_request(
        app,
        "GET",
        "/api/v1/knowledge-base/documents",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert e_code == 200
    assert {item["original_filename"] for item in e_list["items"]} == {
        "pub_cnc1.txt",
        "int_mach.txt",
        "conf_mach.txt",
    }

    # ENGINEER cannot read RESTRICTED document -> 403 + KB_DOCUMENT_ACCESS_DENIED
    deny_code, _ = _asgi_bytes_request(
        app,
        "GET",
        f"/api/v1/knowledge-base/documents/{created_by_name['rest_mach.txt']}",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert deny_code == 403
    assert any(a.action == "KB_DOCUMENT_ACCESS_DENIED" for a in store.audit_logs)

    # ENGINEER filtering by PRESS-001 -> 403
    scope_code, _ = _asgi_bytes_request(
        app,
        "GET",
        "/api/v1/knowledge-base/documents?machine_id=PRESS-001",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert scope_code == 403

    # Unknown UUID -> 404
    missing_code, _ = _asgi_bytes_request(
        app,
        "GET",
        f"/api/v1/knowledge-base/documents/{uuid.uuid4()}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert missing_code == 404


def test_local_document_storage_rejects_path_traversal(tmp_path: Path) -> None:
    """LocalDocumentStorage strictly enforces opaque UUID keys within configured root."""
    storage = LocalDocumentStorage(tmp_path)
    with pytest.raises(DocumentStorageError):
        storage.resolve_safe_path("../escape.pdf")
    with pytest.raises(DocumentStorageError):
        storage.resolve_safe_path("sub/file.pdf")
    with pytest.raises(DocumentStorageError):
        storage.resolve_safe_path("not-a-uuid.exe")


def test_local_document_storage_cleans_up_partial_file_on_write_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mid-write OSError during save_bytes deletes the partial file so no orphan stays on disk."""
    import builtins

    storage = LocalDocumentStorage(tmp_path)
    key = storage.build_storage_key(uuid.uuid4(), DocumentFormat.TXT)
    real_open = builtins.open

    class _PartialFailingWriter:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def __enter__(self) -> "_PartialFailingWriter":
            return self

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            self._inner.__exit__(exc_type, exc, tb)

        def write(self, data: bytes) -> int:
            self._inner.write(data[:4])
            raise OSError("Simulated disk full during write")

    def _patched_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        fh = real_open(file, mode, *args, **kwargs)
        if mode == "xb":
            return _PartialFailingWriter(fh)
        return fh

    monkeypatch.setattr(builtins, "open", _patched_open)

    with pytest.raises(DocumentStorageError):
        storage.save_bytes(storage_key=key, raw_bytes=b"partial-write-payload")

    assert not (tmp_path / key).exists()
    assert list(tmp_path.iterdir()) == []


def test_malformed_multipart_payload_returns_400_and_audits(tmp_path: Path) -> None:
    """Malformed multipart boundary/headers return 400 Bad Request cleanly with audit log."""
    store = _KBTestStore()
    storage_dir = tmp_path / "kb_docs"
    app = _build_kb_test_app(store, storage_dir)
    _, engineer_token = _seed_actor(
        store,
        role=UserRole.ENGINEER,
        department="Machining",
        machine_codes=["CNC-001"],
    )

    code, payload = _asgi_bytes_request(
        app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=b"--not-a-valid-multipart-stream",
        headers={
            "Authorization": f"Bearer {engineer_token}",
            "Content-Type": "multipart/form-data",
        },
    )
    assert code == 400
    assert isinstance(payload.get("detail"), str)
    assert "boundary" in payload["detail"].lower() or "multipart" in payload["detail"].lower()
    assert any(a.action == "KB_DOCUMENT_UPLOAD_REJECTED" for a in store.audit_logs)


def test_delete_and_reindex_enforce_rbac_isolation_audit_and_cleanup(tmp_path: Path) -> None:
    """DELETE & POST /reindex enforce role, machine, dept, ADR-008, forged-body, and cleanup."""
    store = _KBTestStore()
    storage_dir = tmp_path / "kb_docs"
    app = _build_kb_test_app(store, storage_dir)

    _, admin_token = _seed_actor(store, role=UserRole.ADMIN, department="Operations")
    _, viewer_token = _seed_actor(
        store, role=UserRole.VIEWER, department="Machining", machine_codes=["CNC-001"]
    )
    _, engineer_token = _seed_actor(
        store, role=UserRole.ENGINEER, department="Machining", machine_codes=["CNC-001"]
    )

    seeded_docs: dict[str, dict[str, Any]] = {}
    upload_cases = [
        ("CNC-001", "Machining", "CONFIDENTIAL", "eng_cnc1.txt", b"engineer cnc1 sop\n"),
        ("CNC-001", "Quality", "CONFIDENTIAL", "qual_cnc1.txt", b"quality cnc1 sop\n"),
        ("CNC-001", "Machining", "RESTRICTED", "rest_cnc1.txt", b"restricted cnc1 sop\n"),
        ("PRESS-001", "Machining", "INTERNAL", "eng_press1.txt", b"machining press1 sop\n"),
    ]
    for mid, dept, level, fname, raw in upload_cases:
        body, ctype = _encode_multipart_formdata(
            fields={
                "machine_id": mid,
                "machine_type": "Industrial Asset",
                "department": dept,
                "version": "1.0",
                "access_level": level,
            },
            files={"file": (fname, raw, "text/plain")},
        )
        code, created = _asgi_bytes_request(
            app,
            "POST",
            "/api/v1/knowledge-base/documents",
            raw_body=body,
            headers={"Authorization": f"Bearer {admin_token}", "Content-Type": ctype},
        )
        assert code == 201
        seeded_docs[fname] = created

    eng_doc_id = seeded_docs["eng_cnc1.txt"]["id"]
    qual_doc_id = seeded_docs["qual_cnc1.txt"]["id"]
    rest_doc_id = seeded_docs["rest_cnc1.txt"]["id"]
    press_doc_id = seeded_docs["eng_press1.txt"]["id"]

    # 1. Unauthenticated -> 401
    c_u_re, _ = _asgi_bytes_request(
        app, "POST", f"/api/v1/knowledge-base/documents/{eng_doc_id}/reindex"
    )
    c_u_del, _ = _asgi_bytes_request(
        app, "DELETE", f"/api/v1/knowledge-base/documents/{eng_doc_id}"
    )
    assert c_u_re == 401
    assert c_u_del == 401

    # 2. VIEWER denied -> 403 on both reindex and delete
    c_v_re, _ = _asgi_bytes_request(
        app,
        "POST",
        f"/api/v1/knowledge-base/documents/{eng_doc_id}/reindex",
        headers={"Authorization": f"Bearer {viewer_token}"},
    )
    c_v_del, _ = _asgi_bytes_request(
        app,
        "DELETE",
        f"/api/v1/knowledge-base/documents/{eng_doc_id}",
        headers={"Authorization": f"Bearer {viewer_token}"},
    )
    assert c_v_re == 403
    assert c_v_del == 403

    # 3. ENGINEER cross-machine, cross-dept, and RESTRICTED denied -> 403 + AuditLog
    for target_id in (press_doc_id, qual_doc_id, rest_doc_id):
        re_code, _ = _asgi_bytes_request(
            app,
            "POST",
            f"/api/v1/knowledge-base/documents/{target_id}/reindex",
            headers={"Authorization": f"Bearer {engineer_token}"},
        )
        del_code, _ = _asgi_bytes_request(
            app,
            "DELETE",
            f"/api/v1/knowledge-base/documents/{target_id}",
            headers={"Authorization": f"Bearer {engineer_token}"},
        )
        assert re_code == 403
        assert del_code == 403
    assert any(a.action == "KB_DOCUMENT_REINDEX_DENIED" for a in store.audit_logs)
    assert any(a.action == "KB_DOCUMENT_DELETE_DENIED" for a in store.audit_logs)

    # 4. Forged client fields rejected -> 422 + audit
    forged_body = json.dumps({"role": "ADMIN", "status": "INDEXED"}).encode()
    f_re, _ = _asgi_bytes_request(
        app,
        "POST",
        f"/api/v1/knowledge-base/documents/{eng_doc_id}/reindex",
        raw_body=forged_body,
        headers={
            "Authorization": f"Bearer {engineer_token}",
            "Content-Type": "application/json",
        },
    )
    f_del, _ = _asgi_bytes_request(
        app,
        "DELETE",
        f"/api/v1/knowledge-base/documents/{eng_doc_id}",
        raw_body=forged_body,
        headers={
            "Authorization": f"Bearer {engineer_token}",
            "Content-Type": "application/json",
        },
    )
    assert f_re == 422
    assert f_del == 422
    assert any(a.action == "KB_DOCUMENT_REINDEX_REJECTED" for a in store.audit_logs)
    assert any(a.action == "KB_DOCUMENT_DELETE_REJECTED" for a in store.audit_logs)

    # 5. Unknown UUID -> 404
    missing_id = uuid.uuid4()
    m_re, _ = _asgi_bytes_request(
        app,
        "POST",
        f"/api/v1/knowledge-base/documents/{missing_id}/reindex",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    m_del, _ = _asgi_bytes_request(
        app,
        "DELETE",
        f"/api/v1/knowledge-base/documents/{missing_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert m_re == 404
    assert m_del == 404

    # 6. Authorized ENGINEER re-index performs real extraction, chunking, embedding, & persistence
    ok_re, re_payload = _asgi_bytes_request(
        app,
        "POST",
        f"/api/v1/knowledge-base/documents/{eng_doc_id}/reindex",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert ok_re == 200, re_payload
    assert re_payload["status"] == DocumentStatus.INDEXED.value
    assert re_payload["chunk_count"] >= 1
    assert re_payload["embedding_dimensions"] == EMBEDDING_DIMENSION
    eng_doc = next(d for d in store.documents if str(d.id) == eng_doc_id)
    assert eng_doc.status == DocumentStatus.INDEXED.value
    assert eng_doc.chunk_count == re_payload["chunk_count"]
    assert len([c for c in store.chunks if str(c.document_id) == eng_doc_id]) == eng_doc.chunk_count
    assert any(a.action == "KB_DOCUMENT_INDEXING_STARTED" for a in store.audit_logs)
    assert any(a.action == "KB_DOCUMENT_INDEXED" for a in store.audit_logs)

    # Re-indexing again replaces chunks without duplicates
    ok_re_again, re_again_payload = _asgi_bytes_request(
        app,
        "POST",
        f"/api/v1/knowledge-base/documents/{eng_doc_id}/reindex",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert ok_re_again == 200
    assert re_again_payload["chunk_count"] == eng_doc.chunk_count
    assert len([c for c in store.chunks if str(c.document_id) == eng_doc_id]) == eng_doc.chunk_count

    # 7. DB failure during delete rolls back safely and does NOT unlink file on disk
    class _FailingDeleteSession(_KBFakeSession):
        def __init__(self, test_store: _KBTestStore) -> None:
            super().__init__(test_store)
            self._armed = True

        def commit(self) -> None:
            if self._armed and self._pending_deletes:
                self._armed = False
                raise RuntimeError("Simulated DB failure postgresql://user:secret@db/x")
            super().commit()

    failing_del_app = _build_kb_test_app(
        store, storage_dir, session_override=_FailingDeleteSession(store)
    )
    fail_del_code, fail_del_payload = _asgi_bytes_request(
        failing_del_app,
        "DELETE",
        f"/api/v1/knowledge-base/documents/{eng_doc_id}",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert fail_del_code == 500
    assert "postgresql://" not in json.dumps(fail_del_payload)
    eng_file = storage_dir / seeded_docs["eng_cnc1.txt"]["storage_key"]
    assert eng_file.exists()

    # 8. Authorized ENGINEER deletes scoped document -> 200, DB row + local binary removed
    ok_del, del_payload = _asgi_bytes_request(
        app,
        "DELETE",
        f"/api/v1/knowledge-base/documents/{eng_doc_id}",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert ok_del == 200
    assert del_payload == {
        "id": eng_doc_id,
        "original_filename": "eng_cnc1.txt",
        "machine_id": "CNC-001",
        "status": "DELETED",
    }
    assert not eng_file.exists()
    assert all(str(d.id) != eng_doc_id for d in store.documents)
    assert any(a.action == "KB_DOCUMENT_DELETED" for a in store.audit_logs)

    after_get, _ = _asgi_bytes_request(
        app,
        "GET",
        f"/api/v1/knowledge-base/documents/{eng_doc_id}",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert after_get == 404

    # 9. ADMIN triggers re-index (200) then deletes RESTRICTED doc cleanly -> 200
    admin_re, admin_re_payload = _asgi_bytes_request(
        app,
        "POST",
        f"/api/v1/knowledge-base/documents/{rest_doc_id}/reindex",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_re == 200
    assert admin_re_payload["status"] == DocumentStatus.INDEXED.value

    admin_del, _ = _asgi_bytes_request(
        app,
        "DELETE",
        f"/api/v1/knowledge-base/documents/{rest_doc_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_del == 200
    assert not (storage_dir / seeded_docs["rest_cnc1.txt"]["storage_key"]).exists()
    assert all(str(c.document_id) != rest_doc_id for c in store.chunks)


def test_reindex_failure_recovery_retry_concurrency_and_db_rollback(tmp_path: Path) -> None:
    """Verify 409 concurrent lock, 422 extraction failure, 503 Ollama retry, and 500 DB rollback."""
    store = _KBTestStore()
    storage_dir = tmp_path / "kb_docs"
    _, engineer_token = _seed_actor(
        store,
        role=UserRole.ENGINEER,
        department="Machining",
        machine_codes=["CNC-001"],
    )

    # 1. Blank-page PDF uploads cleanly on Day 1 endpoint, then fails at extraction (422 -> FAILED)
    working_app = _build_kb_test_app(store, storage_dir)
    blank_pdf = _build_valid_pdf_bytes("Blank Scanned Placeholder")
    body_pdf, ctype_pdf = _encode_multipart_formdata(
        fields={
            "machine_id": "CNC-001",
            "machine_type": "CNC",
            "department": "Machining",
            "version": "1.0",
            "access_level": "CONFIDENTIAL",
        },
        files={"file": ("scanned_blank.pdf", blank_pdf, "application/pdf")},
    )
    up_pdf_code, pdf_meta = _asgi_bytes_request(
        working_app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body_pdf,
        headers={"Authorization": f"Bearer {engineer_token}", "Content-Type": ctype_pdf},
    )
    assert up_pdf_code == 201
    blank_id = pdf_meta["id"]

    fail_ext_code, fail_ext_payload = _asgi_bytes_request(
        working_app,
        "POST",
        f"/api/v1/knowledge-base/documents/{blank_id}/reindex",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert fail_ext_code == 422
    assert "OCR" in fail_ext_payload["detail"]
    blank_doc = next(d for d in store.documents if str(d.id) == blank_id)
    assert blank_doc.status == DocumentStatus.FAILED.value
    assert blank_doc.chunk_count == 0
    assert blank_doc.error_message is not None
    assert str(tmp_path) not in blank_doc.error_message

    # 2. Upload valid TXT -> fail on offline Ollama (503) -> retry succeeds (200 -> INDEXED)
    body_txt, ctype_txt = _encode_multipart_formdata(
        fields={
            "machine_id": "CNC-001",
            "machine_type": "CNC",
            "department": "Machining",
            "version": "1.0",
            "access_level": "CONFIDENTIAL",
        },
        files={"file": ("spindle_sop.txt", b"Check spindle bearing temp daily.\n", "text/plain")},
    )
    up_txt_code, txt_meta = _asgi_bytes_request(
        working_app,
        "POST",
        "/api/v1/knowledge-base/documents",
        raw_body=body_txt,
        headers={"Authorization": f"Bearer {engineer_token}", "Content-Type": ctype_txt},
    )
    assert up_txt_code == 201
    txt_id = txt_meta["id"]

    offline_app = _build_kb_test_app(
        store,
        storage_dir,
        model_router_override=_make_fake_embed_router(reachable=False),
    )
    off_code, _ = _asgi_bytes_request(
        offline_app,
        "POST",
        f"/api/v1/knowledge-base/documents/{txt_id}/reindex",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert off_code == 503
    txt_doc = next(d for d in store.documents if str(d.id) == txt_id)
    assert txt_doc.status == DocumentStatus.FAILED.value
    assert txt_doc.chunk_count == 0

    # Concurrent indexing check -> 409 Conflict
    txt_doc.status = DocumentStatus.INDEXING.value
    conflict_code, _ = _asgi_bytes_request(
        working_app,
        "POST",
        f"/api/v1/knowledge-base/documents/{txt_id}/reindex",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert conflict_code == 409
    assert any(a.action == "KB_DOCUMENT_REINDEX_CONFLICT" for a in store.audit_logs)

    # Restore FAILED and retry with live mock router -> 200 INDEXED
    txt_doc.status = DocumentStatus.FAILED.value
    retry_code, retry_payload = _asgi_bytes_request(
        working_app,
        "POST",
        f"/api/v1/knowledge-base/documents/{txt_id}/reindex",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert retry_code == 200
    assert retry_payload["status"] == DocumentStatus.INDEXED.value
    assert retry_payload["chunk_count"] >= 1
    assert txt_doc.error_message is None

    # 3. DB failure during chunk persistence rolls back safely & keeps previously committed chunks
    class _FailingChunkCommitSession(_KBFakeSession):
        def __init__(self, test_store: _KBTestStore) -> None:
            super().__init__(test_store)
            self._armed = True

        def commit(self) -> None:
            if self._armed and any(
                isinstance(o, DocumentChunk) for o in self._pending + self._flushed
            ):
                self._armed = False
                raise RuntimeError("Simulated DB failure postgresql://user:secret@db/x")
            super().commit()

    db_fail_app = _build_kb_test_app(
        store,
        storage_dir,
        session_override=_FailingChunkCommitSession(store),
    )
    db_fail_code, db_fail_payload = _asgi_bytes_request(
        db_fail_app,
        "POST",
        f"/api/v1/knowledge-base/documents/{txt_id}/reindex",
        headers={"Authorization": f"Bearer {engineer_token}"},
    )
    assert db_fail_code == 500
    assert "postgresql://" not in json.dumps(db_fail_payload)
    assert txt_doc.status == DocumentStatus.FAILED.value
    assert (
        len([c for c in store.chunks if str(c.document_id) == txt_id])
        == retry_payload["chunk_count"]
    )
