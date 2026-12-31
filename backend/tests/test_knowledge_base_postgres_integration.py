"""Isolated live PostgreSQL integration tests for Day 15 KB models, migrations, and APIs."""

import json
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic.config import Config
from fastapi import FastAPI
from psycopg import sql
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.ai.router import get_model_router_dep
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.db.seed import seed_initial_assets
from app.db.session import create_db_engine, create_session_factory, get_db_dep
from app.knowledge_base import LocalDocumentStorage, get_document_storage_dep
from app.main import create_app
from app.models.asset import Asset
from app.models.enums import DocumentStatus, UserRole
from app.models.knowledge_base import EMBEDDING_DIMENSION, Document, DocumentChunk
from app.models.operations import AuditLog
from app.models.user import User, UserMachineScope
from tests.test_knowledge_base_indexing import _make_text_pdf_bytes
from tests.test_knowledge_base_upload import (
    _build_valid_docx_bytes,
    _encode_multipart_formdata,
    _make_fake_embed_router,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEMP_DB_NAME = "sovereign_workbench_day15_kb_test"


async def _asgi_bytes_request_async(
    application: FastAPI,
    method: str,
    path: str,
    *,
    raw_body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    """Run one ASGI HTTP call asynchronously for PostgreSQL integration tests."""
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

    await application(scope, receive, send)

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


@pytest.mark.postgres
async def test_kb_migration_pgvector_upload_api_and_audit_postgres(tmp_path: Path) -> None:
    """Verify 0003 migration lifecycle, pgvector(768), upload API, and audit persistence."""
    base_settings = Settings()
    admin_dsn = (
        f"postgresql://{base_settings.POSTGRES_USER}:"
        f"{base_settings.POSTGRES_PASSWORD.get_secret_value()}"
        f"@{base_settings.POSTGRES_HOST}:{base_settings.POSTGRES_PORT}/{base_settings.POSTGRES_DB}"
    )
    test_db_url = (
        f"postgresql+psycopg://{base_settings.POSTGRES_USER}:"
        f"{base_settings.POSTGRES_PASSWORD.get_secret_value()}"
        f"@{base_settings.POSTGRES_HOST}:{base_settings.POSTGRES_PORT}/{TEMP_DB_NAME}"
    )

    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(TEMP_DB_NAME))
        )
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEMP_DB_NAME)))

    try:
        alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", test_db_url)
        command.upgrade(alembic_cfg, "head")
        command.downgrade(alembic_cfg, "0002_diagnostic_sessions")
        command.upgrade(alembic_cfg, "head")

        # Verify pgvector extension & Vector(768) column type directly
        test_pg_dsn = (
            f"postgresql://{base_settings.POSTGRES_USER}:"
            f"{base_settings.POSTGRES_PASSWORD.get_secret_value()}"
            f"@{base_settings.POSTGRES_HOST}:{base_settings.POSTGRES_PORT}/{TEMP_DB_NAME}"
        )
        with psycopg.connect(test_pg_dsn) as conn:
            ext_row = conn.execute(
                "SELECT extname FROM pg_extension WHERE extname = 'vector'"
            ).fetchone()
            assert ext_row == ("vector",)
            col_type_row = conn.execute(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid = 'document_chunks'::regclass AND attname = 'embedding'"
            ).fetchone()
            assert col_type_row == (f"vector({EMBEDDING_DIMENSION})",)

        engine = create_db_engine(test_db_url)
        session_factory = create_session_factory(engine)
        try:
            with session_factory() as db:
                with db.begin():
                    seed_initial_assets(db)
                    engineer = User(
                        name="Day15 Postgres Engineer",
                        email="day15.eng@plant.local",
                        department="Machining",
                        role=UserRole.ENGINEER.value,
                        hashed_password=hash_password("EngineerPass!123"),
                        is_active=True,
                    )
                    viewer = User(
                        name="Day15 Postgres Viewer",
                        email="day15.viewer@plant.local",
                        department="Machining",
                        role=UserRole.VIEWER.value,
                        hashed_password=hash_password("ViewerPass!123"),
                        is_active=True,
                    )
                    db.add(engineer)
                    db.add(viewer)
                    db.flush()

                    cnc_asset = db.scalar(select(Asset).where(Asset.asset_id == "CNC-001"))
                    assert cnc_asset is not None
                    db.add(UserMachineScope(user_id=engineer.id, asset_id=cnc_asset.id))
                    db.add(UserMachineScope(user_id=viewer.id, asset_id=cnc_asset.id))

                    engineer_id = engineer.id
                    viewer_id = viewer.id

            storage_dir = tmp_path / "pg_kb_docs"
            app_settings = Settings(
                DATABASE_URL=test_db_url,
                DOCUMENT_STORAGE_PATH=str(storage_dir),
                MAX_UPLOAD_SIZE_MB=25,
            )
            application = create_app(settings_override=app_settings)

            def _override_db() -> Any:
                with session_factory() as session:
                    yield session

            application.dependency_overrides[get_db_dep] = _override_db
            application.dependency_overrides[get_document_storage_dep] = lambda: (
                LocalDocumentStorage(storage_dir)
            )
            application.dependency_overrides[get_model_router_dep] = lambda: (
                _make_fake_embed_router()
            )

            eng_token, _ = create_access_token(
                subject=str(engineer_id),
                role=UserRole.ENGINEER.value,
                settings=app_settings,
            )
            viewer_token, _ = create_access_token(
                subject=str(viewer_id),
                role=UserRole.VIEWER.value,
                settings=app_settings,
            )

            pdf_bytes = _make_text_pdf_bytes(
                ["CNC-001 Bearing Service Manual Page 1: Oil Temperature Limit 85 C."]
            )
            body, ctype = _encode_multipart_formdata(
                fields={
                    "machine_id": "CNC-001",
                    "machine_type": "CNC Milling Machine",
                    "department": "Machining",
                    "version": "1.0",
                    "access_level": "CONFIDENTIAL",
                },
                files={"file": ("cnc001_service.pdf", pdf_bytes, "application/pdf")},
            )

            # 1. VIEWER denied -> 403
            v_code, _ = await _asgi_bytes_request_async(
                application,
                "POST",
                "/api/v1/knowledge-base/documents",
                raw_body=body,
                headers={"Authorization": f"Bearer {viewer_token}", "Content-Type": ctype},
            )
            assert v_code == 403

            # 2. ENGINEER valid PDF upload -> 201
            code, created = await _asgi_bytes_request_async(
                application,
                "POST",
                "/api/v1/knowledge-base/documents",
                raw_body=body,
                headers={"Authorization": f"Bearer {eng_token}", "Content-Type": ctype},
            )
            assert code == 201, created
            doc_id = uuid.UUID(created["id"])
            assert created["status"] == DocumentStatus.UPLOADED.value
            assert created["chunk_count"] == 0
            assert (storage_dir / created["storage_key"]).read_bytes() == pdf_bytes

            # 3. Duplicate checksum -> 409
            dup_code, _ = await _asgi_bytes_request_async(
                application,
                "POST",
                "/api/v1/knowledge-base/documents",
                raw_body=body,
                headers={"Authorization": f"Bearer {eng_token}", "Content-Type": ctype},
            )
            assert dup_code == 409

            # 4. GET list & detail respect ADR-008
            e_get_code, e_doc = await _asgi_bytes_request_async(
                application,
                "GET",
                f"/api/v1/knowledge-base/documents/{doc_id}",
                headers={"Authorization": f"Bearer {eng_token}"},
            )
            assert e_get_code == 200
            assert e_doc["id"] == str(doc_id)

            v_get_code, _ = await _asgi_bytes_request_async(
                application,
                "GET",
                f"/api/v1/knowledge-base/documents/{doc_id}",
                headers={"Authorization": f"Bearer {viewer_token}"},
            )
            assert v_get_code == 403

            # 5. DocumentChunk Vector(768) persistence, unique chunk idx, cascade delete
            vector_768 = [0.001] * EMBEDDING_DIMENSION
            with session_factory() as db:
                with db.begin():
                    chunk = DocumentChunk(
                        document_id=doc_id,
                        chunk_index=0,
                        chunk_text="Inspect main spindle bearing clearance every 500 hours.",
                        page_number=1,
                        embedding=vector_768,
                        machine_id="CNC-001",
                        machine_type="CNC Milling Machine",
                        department="Machining",
                        version="1.0",
                        access_level="CONFIDENTIAL",
                        metadata_json={"section": "3.2", "page": 1},
                    )
                    db.add(chunk)

                with pytest.raises(IntegrityError):
                    with db.begin():
                        db.add(
                            DocumentChunk(
                                document_id=doc_id,
                                chunk_index=0,
                                chunk_text="Duplicate chunk index",
                                page_number=1,
                                embedding=vector_768,
                                machine_id="CNC-001",
                                machine_type="CNC Milling Machine",
                                department="Machining",
                                version="1.0",
                                access_level="CONFIDENTIAL",
                                metadata_json={},
                            )
                        )

                audits = list(db.scalars(select(AuditLog)))
                actions = {a.action for a in audits}
                assert "KB_DOCUMENT_UPLOADED" in actions
                assert "KB_DOCUMENT_DUPLICATE_REJECTED" in actions
                assert "RBAC_AUTHORIZATION_DENIED" in actions
                assert "KB_DOCUMENT_ACCESS_DENIED" in actions

            # 6. Role-restricted re-index & DELETE (cascades chunks, unlinks file, audits)
            v_reindex_code, _ = await _asgi_bytes_request_async(
                application,
                "POST",
                f"/api/v1/knowledge-base/documents/{doc_id}/reindex",
                headers={"Authorization": f"Bearer {viewer_token}"},
            )
            assert v_reindex_code == 403

            e_reindex_code, e_reindex_payload = await _asgi_bytes_request_async(
                application,
                "POST",
                f"/api/v1/knowledge-base/documents/{doc_id}/reindex",
                headers={"Authorization": f"Bearer {eng_token}"},
            )
            assert e_reindex_code == 200
            assert e_reindex_payload["status"] == DocumentStatus.INDEXED.value
            assert e_reindex_payload["chunk_count"] >= 1
            assert e_reindex_payload["embedding_dimensions"] == EMBEDDING_DIMENSION

            v_del_code, _ = await _asgi_bytes_request_async(
                application,
                "DELETE",
                f"/api/v1/knowledge-base/documents/{doc_id}",
                headers={"Authorization": f"Bearer {viewer_token}"},
            )
            assert v_del_code == 403

            e_del_code, e_del_payload = await _asgi_bytes_request_async(
                application,
                "DELETE",
                f"/api/v1/knowledge-base/documents/{doc_id}",
                headers={"Authorization": f"Bearer {eng_token}"},
            )
            assert e_del_code == 200
            assert e_del_payload["status"] == "DELETED"
            assert not (storage_dir / created["storage_key"]).exists()

            repeat_del_code, _ = await _asgi_bytes_request_async(
                application,
                "DELETE",
                f"/api/v1/knowledge-base/documents/{doc_id}",
                headers={"Authorization": f"Bearer {eng_token}"},
            )
            assert repeat_del_code == 404

            with session_factory() as db:
                remaining_doc = db.scalar(select(Document).where(Document.id == doc_id))
                assert remaining_doc is None
                remaining_chunks = list(
                    db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == doc_id))
                )
                assert remaining_chunks == []
                final_actions = {a.action for a in db.scalars(select(AuditLog))}
                assert "KB_DOCUMENT_INDEXED" in final_actions
                assert "KB_DOCUMENT_DELETED" in final_actions
        finally:
            engine.dispose()
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(TEMP_DB_NAME)
                )
            )


@pytest.mark.postgres
@pytest.mark.ollama
async def test_live_kb_upload_extract_chunk_embed_postgres_and_ollama(tmp_path: Path) -> None:
    """E2E live test: upload PDF/DOCX/CSV -> extract/chunk -> Ollama nomic-embed -> pgvector."""
    live_db_name = "sovereign_workbench_day16_kb_live_test"
    base_settings = Settings()
    admin_dsn = (
        f"postgresql://{base_settings.POSTGRES_USER}:"
        f"{base_settings.POSTGRES_PASSWORD.get_secret_value()}"
        f"@{base_settings.POSTGRES_HOST}:{base_settings.POSTGRES_PORT}/{base_settings.POSTGRES_DB}"
    )
    test_db_url = (
        f"postgresql+psycopg://{base_settings.POSTGRES_USER}:"
        f"{base_settings.POSTGRES_PASSWORD.get_secret_value()}"
        f"@{base_settings.POSTGRES_HOST}:{base_settings.POSTGRES_PORT}/{live_db_name}"
    )

    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(live_db_name))
        )
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(live_db_name)))

    try:
        alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", test_db_url)
        command.upgrade(alembic_cfg, "head")

        engine = create_db_engine(test_db_url)
        session_factory = create_session_factory(engine)
        try:
            with session_factory() as db:
                with db.begin():
                    seed_initial_assets(db)
                    engineer = User(
                        name="Day16 Live Engineer",
                        email="day16.live@plant.local",
                        department="Machining",
                        role=UserRole.ENGINEER.value,
                        hashed_password=hash_password("EngineerLive!123"),
                        is_active=True,
                    )
                    db.add(engineer)
                    db.flush()
                    cnc_asset = db.scalar(select(Asset).where(Asset.asset_id == "CNC-001"))
                    assert cnc_asset is not None
                    db.add(UserMachineScope(user_id=engineer.id, asset_id=cnc_asset.id))
                    engineer_id = engineer.id

            storage_dir = tmp_path / "live_kb_docs"
            app_settings = Settings(
                DATABASE_URL=test_db_url,
                DOCUMENT_STORAGE_PATH=str(storage_dir),
                RAG_CHUNK_SIZE_CHARS=300,
                RAG_CHUNK_OVERLAP_CHARS=40,
                RAG_EMBEDDING_BATCH_SIZE=8,
            )
            application = create_app(settings_override=app_settings)

            def _override_db() -> Any:
                with session_factory() as session:
                    yield session

            application.dependency_overrides[get_db_dep] = _override_db
            application.dependency_overrides[get_document_storage_dep] = lambda: (
                LocalDocumentStorage(storage_dir)
            )

            async with application.router.lifespan_context(application):
                eng_token, _ = create_access_token(
                    subject=str(engineer_id),
                    role=UserRole.ENGINEER.value,
                    settings=app_settings,
                )

                multipage_pdf = _make_text_pdf_bytes(
                    [
                        (
                            "CNC-001 Spindle Manual Page 1: Monitor temperature above 78 C "
                            "and vibration."
                        ),
                        None,
                        (
                            "CNC-001 Spindle Manual Page 3: Replace bearing cartridge if RMS "
                            "exceeds 7.0 mm/s."
                        ),
                    ]
                )
                docx_bytes = _build_valid_docx_bytes(
                    "CNC-001 Lubrication Procedure: Verify oil mist flow rate every 8 hours."
                )
                csv_bytes = (
                    b"sensor,warning,critical\r\n"
                    b'temperature,78.0,"92.0, immediate shutdown check"\r\n'
                )

                samples = [
                    ("manual_multipage.pdf", multipage_pdf, "application/pdf"),
                    (
                        "lubrication.docx",
                        docx_bytes,
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    ),
                    ("limits.csv", csv_bytes, "text/csv"),
                ]

                uploaded_ids: list[uuid.UUID] = []
                for fname, raw, mime in samples:
                    body, ctype = _encode_multipart_formdata(
                        fields={
                            "machine_id": "CNC-001",
                            "machine_type": "CNC Milling Machine",
                            "department": "Machining",
                            "version": "1.0",
                            "access_level": "CONFIDENTIAL",
                        },
                        files={"file": (fname, raw, mime)},
                    )
                    up_code, up_meta = await _asgi_bytes_request_async(
                        application,
                        "POST",
                        "/api/v1/knowledge-base/documents",
                        raw_body=body,
                        headers={"Authorization": f"Bearer {eng_token}", "Content-Type": ctype},
                    )
                    assert up_code == 201, up_meta
                    assert up_meta["status"] == DocumentStatus.UPLOADED.value
                    uploaded_ids.append(uuid.UUID(up_meta["id"]))

                for doc_uuid in uploaded_ids:
                    idx_code, idx_meta = await _asgi_bytes_request_async(
                        application,
                        "POST",
                        f"/api/v1/knowledge-base/documents/{doc_uuid}/reindex",
                        headers={"Authorization": f"Bearer {eng_token}"},
                    )
                    assert idx_code == 200, idx_meta
                    assert idx_meta["status"] == DocumentStatus.INDEXED.value
                    assert idx_meta["chunk_count"] >= 1
                    assert idx_meta["embedding_dimensions"] == EMBEDDING_DIMENSION
                    assert "nomic-embed-text" in idx_meta["embedding_model"]

                # Re-index PDF again cleanly without creating duplicate chunk indexes
                pdf_id = uploaded_ids[0]
                re_code, re_meta = await _asgi_bytes_request_async(
                    application,
                    "POST",
                    f"/api/v1/knowledge-base/documents/{pdf_id}/reindex",
                    headers={"Authorization": f"Bearer {eng_token}"},
                )
                assert re_code == 200, re_meta

                with session_factory() as db:
                    pdf_chunks = list(
                        db.scalars(
                            select(DocumentChunk)
                            .where(DocumentChunk.document_id == pdf_id)
                            .order_by(DocumentChunk.chunk_index.asc())
                        )
                    )
                    assert [c.chunk_index for c in pdf_chunks] == list(range(len(pdf_chunks)))
                    assert {c.page_number for c in pdf_chunks} == {1, 3}
                    assert all(
                        c.embedding is not None and len(c.embedding) == EMBEDDING_DIMENSION
                        for c in pdf_chunks
                    )
                    assert any(abs(float(v)) > 0.0 for v in pdf_chunks[0].embedding or [])

                    # Delete PDF and verify cascade cleanup in PostgreSQL + disk
                    del_code, _ = await _asgi_bytes_request_async(
                        application,
                        "DELETE",
                        f"/api/v1/knowledge-base/documents/{pdf_id}",
                        headers={"Authorization": f"Bearer {eng_token}"},
                    )
                    assert del_code == 200
                    assert (
                        list(
                            db.scalars(
                                select(DocumentChunk).where(DocumentChunk.document_id == pdf_id)
                            )
                        )
                        == []
                    )
        finally:
            engine.dispose()
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(live_db_name)
                )
            )
