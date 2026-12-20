"""Genuine isolated PostgreSQL tests for Day 5 AuditLog persistence and immutability.

Uses a dedicated disposable PostgreSQL database (`sovereign_workbench_audit_test`)
so the development database (`sovereign_workbench`) is never modified or reset.
"""

import json
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic.config import Config
from fastapi import FastAPI
from psycopg import sql
from sqlalchemy import func, select

from alembic import command
from app.core.config import Settings
from app.core.security import hash_password
from app.db.seed import seed_initial_assets
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.enums import UserRole
from app.models.operations import AuditLog
from app.models.user import User
from app.services.audit_service import record_audit_event

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEMP_DB_NAME = "sovereign_workbench_audit_test"


def _drive_coro(coro: Coroutine[Any, Any, Any]) -> Any:
    try:
        while True:
            coro.send(None)
    except StopIteration as stop:
        return stop.value


def _asgi_request(
    application: FastAPI,
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    raw_body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    req_headers: list[tuple[bytes, bytes]] = []
    if json_body is not None:
        req_headers.append((b"content-type", b"application/json"))
    for key, val in (headers or {}).items():
        req_headers.append((key.lower().encode("ascii"), val.encode("ascii")))

    messages: list[dict[str, Any]] = []
    sent_body = False

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": req_headers,
        "scheme": "http",
        "server": ("testserver", 80),
    }
    _drive_coro(application(scope, receive, send))
    start_msg = next(msg for msg in messages if msg["type"] == "http.response.start")
    body_bytes = b"".join(
        msg.get("body", b"") for msg in messages if msg["type"] == "http.response.body"
    )
    return int(start_msg["status"]), json.loads(body_bytes.decode("utf-8"))


@pytest.mark.postgres
def test_audit_trail_persistence_immutability_and_rollback_against_postgresql() -> None:
    """Verify AuditLog persistence, redaction, rollback, and ORM immutability on PostgreSQL."""
    base_settings = Settings()
    admin_dsn = (
        f"postgresql://{base_settings.POSTGRES_USER}:{base_settings.POSTGRES_PASSWORD.get_secret_value()}"
        f"@{base_settings.POSTGRES_HOST}:{base_settings.POSTGRES_PORT}/{base_settings.POSTGRES_DB}"
    )
    test_db_url = (
        f"postgresql+psycopg://{base_settings.POSTGRES_USER}:"
        f"{base_settings.POSTGRES_PASSWORD.get_secret_value()}"
        f"@{base_settings.POSTGRES_HOST}:{base_settings.POSTGRES_PORT}/{TEMP_DB_NAME}"
    )

    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(TEMP_DB_NAME)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEMP_DB_NAME)))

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
                    db.add(
                        User(
                            name="Audit Admin",
                            email="audit.admin@plant.local",
                            department="Security",
                            role=UserRole.ADMIN.value,
                            hashed_password=hash_password("AuditAdminPass123"),
                            is_active=True,
                        )
                    )
                    db.add(
                        User(
                            name="Disabled Operator",
                            email="disabled.op@plant.local",
                            department="Machining",
                            role=UserRole.VIEWER.value,
                            hashed_password=hash_password("DisabledPass123"),
                            is_active=False,
                        )
                    )
        finally:
            engine.dispose()

        test_settings = Settings(
            _env_file=None,
            APP_NAME="Sovereign AI Workbench Audit PG Test",
            APP_ENV="testing",
            JWT_SECRET_KEY="pg-audit-integration-test-jwt-secret-key-at-least-32",
            POSTGRES_DB=TEMP_DB_NAME,
            POSTGRES_USER=base_settings.POSTGRES_USER,
            POSTGRES_PASSWORD=base_settings.POSTGRES_PASSWORD.get_secret_value(),
            POSTGRES_HOST=base_settings.POSTGRES_HOST,
            POSTGRES_PORT=base_settings.POSTGRES_PORT,
            DATABASE_URL=test_db_url,
        )
        app = create_app(settings_override=test_settings)
        cm = app.router.lifespan_context(app)
        _drive_coro(cm.__aenter__())
        try:
            # 1. Register viewer, test valid + failed logins
            reg_status, reg_body = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/register",
                json_body={
                    "name": "PG Operator",
                    "email": "pg.op@plant.local",
                    "department": "Machining",
                    "password": "OperatorPgPassword123",
                },
            )
            assert reg_status == 201

            _, viewer_tok_body = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "pg.op@plant.local", "password": "OperatorPgPassword123"},
            )
            viewer_tok = viewer_tok_body["access_token"]

            bad_login, _ = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "pg.op@plant.local", "password": "WrongPassword123"},
            )
            unknown_login, _ = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "ghost@plant.local", "password": "SomePassword123"},
            )
            inactive_login, _ = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "disabled.op@plant.local", "password": "DisabledPass123"},
            )
            assert bad_login == unknown_login == inactive_login == 401

            # 2. Viewer denied audit logs & unassigned machine
            s_denied_audit, _ = _asgi_request(
                app,
                "GET",
                "/api/v1/audit-logs",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            s_denied_asset, _ = _asgi_request(
                app,
                "GET",
                "/api/v1/assets/CNC-001",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert s_denied_audit == 403
            assert s_denied_asset == 403

            # 3. Admin logs in, assigns CNC-001, and queries /api/v1/audit-logs
            _, admin_tok_body = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "audit.admin@plant.local", "password": "AuditAdminPass123"},
            )
            admin_tok = admin_tok_body["access_token"]

            assign_ok, _ = _asgi_request(
                app,
                "PUT",
                f"/api/v1/admin/users/{reg_body['id']}/machines",
                json_body={"machine_ids": ["CNC-001"]},
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
            assert assign_ok == 200

            audit_status, audit_body = _asgi_request(
                app,
                "GET",
                "/api/v1/audit-logs",
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
            assert audit_status == 200
            assert audit_body["total"] >= 8
            recorded = {(item["action"], item["outcome"]) for item in audit_body["items"]}
            assert ("AUTH_REGISTER", "SUCCESS") in recorded
            assert ("AUTH_LOGIN", "SUCCESS") in recorded
            assert ("AUTH_LOGIN", "FAILURE") in recorded
            assert ("RBAC_AUTHORIZATION_DENIED", "DENIED") in recorded
            assert ("MACHINE_ACCESS_DENIED", "DENIED") in recorded
            assert ("ADMIN_ASSIGN_MACHINES", "SUCCESS") in recorded

            serialized = json.dumps(audit_body)
            for secret_val in (
                "OperatorPgPassword123",
                "WrongPassword123",
                "AuditAdminPass123",
                "DisabledPass123",
                "ghost@plant.local",
                viewer_tok,
                admin_tok,
            ):
                assert secret_val not in serialized

            # 4. Transaction rollback safety & ORM immutability on real PostgreSQL
            with app.state.db_session_factory() as pg_db:
                before_count = int(pg_db.scalar(select(func.count()).select_from(AuditLog)) or 0)

            with app.state.db_session_factory() as tx_db:
                try:
                    with tx_db.begin():
                        record_audit_event(
                            tx_db,
                            action="ROLLED_BACK_ACTION",
                            resource_type="user",
                            outcome="SUCCESS",
                            commit=False,
                        )
                        raise RuntimeError("simulated transaction failure")
                except RuntimeError:
                    pass

            with app.state.db_session_factory() as pg_db:
                after_count = int(pg_db.scalar(select(func.count()).select_from(AuditLog)) or 0)
                assert after_count == before_count

                existing_entry = pg_db.scalar(select(AuditLog).limit(1))
                assert existing_entry is not None
                existing_entry.outcome = "TAMPERED"
                with pytest.raises(ValueError, match="append-only"):
                    pg_db.flush()
                pg_db.rollback()

                existing_entry = pg_db.scalar(select(AuditLog).limit(1))
                assert existing_entry is not None
                pg_db.delete(existing_entry)
                with pytest.raises(ValueError, match="append-only"):
                    pg_db.flush()
                pg_db.rollback()
        finally:
            _drive_coro(cm.__aexit__(None, None, None))
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (TEMP_DB_NAME,),
            )
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(TEMP_DB_NAME)))
