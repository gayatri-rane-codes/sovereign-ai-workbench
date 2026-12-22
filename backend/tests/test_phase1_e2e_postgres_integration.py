"""End-to-end Phase 1 clean-migration and cross-subsystem PostgreSQL verification."""

import json
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic.config import Config
from fastapi import FastAPI
from psycopg import sql
from sqlalchemy import inspect, text

from alembic import command
from app.core.config import Settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.seed import INITIAL_ASSET_IDS, seed_initial_assets
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.enums import UserRole
from app.models.user import User

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEMP_DB_NAME = "sovereign_workbench_phase1_e2e_test"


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
) -> tuple[int, Any, dict[bytes, str]]:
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
    resp_headers = {k.lower(): v.decode("ascii") for k, v in start_msg.get("headers", [])}
    body_bytes = b"".join(
        msg.get("body", b"") for msg in messages if msg["type"] == "http.response.body"
    )
    return int(start_msg["status"]), json.loads(body_bytes.decode("utf-8")), resp_headers


@pytest.mark.postgres
def test_phase1_clean_migration_lifecycle_and_e2e_integration() -> None:
    """Verify clean migration upgrade/downgrade/re-upgrade, seed idempotency, and E2E APIs."""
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

        # 1. Clean DB upgrade -> inspect schema -> downgrade base -> re-upgrade head
        command.upgrade(alembic_cfg, "head")
        mig_engine = create_db_engine(test_db_url)
        try:
            inspector = inspect(mig_engine)
            migrated_tables = set(inspector.get_table_names())
            assert set(Base.metadata.tables.keys()) <= migrated_tables
            assert "alembic_version" in migrated_tables
            with mig_engine.connect() as conn:
                ext_ver = conn.execute(
                    text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                ).scalar()
                assert ext_ver is not None

            command.downgrade(alembic_cfg, "base")
            after_down_tables = set(inspect(mig_engine).get_table_names())
            assert after_down_tables == {"alembic_version"}

            command.upgrade(alembic_cfg, "head")
            command.check(alembic_cfg)

            # 2. Seed initial assets twice and assert deterministic idempotency
            session_factory = create_session_factory(mig_engine)
            with session_factory() as db:
                with db.begin():
                    first = seed_initial_assets(db)
                    second = seed_initial_assets(db)
                    assert first == {"inserted": list(INITIAL_ASSET_IDS), "skipped": []}
                    assert second == {"inserted": [], "skipped": list(INITIAL_ASSET_IDS)}

                    db.add(
                        User(
                            name="Phase1 Admin",
                            email="p1.admin@plant.local",
                            department="Security",
                            role=UserRole.ADMIN.value,
                            hashed_password=hash_password("Phase1AdminPass123"),
                            is_active=True,
                        )
                    )
        finally:
            mig_engine.dispose()

        # 3. Boot FastAPI against freshly migrated DB and verify live health + E2E workflows
        test_settings = Settings(
            _env_file=None,
            APP_NAME="Sovereign AI Workbench Phase 1 E2E",
            APP_ENV="testing",
            JWT_SECRET_KEY="phase1-e2e-integration-test-jwt-secret-key-32",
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
            s_health, b_health, h_health = _asgi_request(
                app,
                "GET",
                "/health",
                headers={"X-Request-ID": "p1-e2e-health"},
            )
            assert s_health == 200
            assert b_health["on_premise_inference"] is True
            assert b_health["read_only_advisory"] is True
            assert b_health["database_checked"] is False
            assert h_health[b"x-request-id"] == "p1-e2e-health"

            s_db, b_db, _ = _asgi_request(app, "GET", "/health/db")
            assert s_db == 200
            assert b_db["database"] == "connected"

            # Admin logs in and provisions ENGINEER scoped to CNC-001
            _, admin_tok_body, _ = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "p1.admin@plant.local", "password": "Phase1AdminPass123"},
            )
            admin_tok = admin_tok_body["access_token"]

            s_eng, eng_body, _ = _asgi_request(
                app,
                "POST",
                "/api/v1/admin/users",
                json_body={
                    "name": "Phase1 Engineer",
                    "email": "p1.eng@plant.local",
                    "department": "Machining",
                    "password": "Phase1EngPass123",
                    "role": "ENGINEER",
                    "machine_ids": ["CNC-001"],
                },
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
            assert s_eng == 201
            assert eng_body["assigned_machines"] == ["CNC-001"]

            _, eng_tok_body, _ = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "p1.eng@plant.local", "password": "Phase1EngPass123"},
            )
            eng_tok = eng_tok_body["access_token"]

            # Public registers a VIEWER (unassigned -> denied on CNC-001 until admin assigns)
            s_reg, viewer_body, _ = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/register",
                json_body={
                    "name": "Phase1 Viewer",
                    "email": "p1.viewer@plant.local",
                    "department": "Machining",
                    "password": "Phase1ViewerPass123",
                },
            )
            assert s_reg == 201
            assert viewer_body["role"] == "VIEWER"

            _, viewer_tok_body, _ = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "p1.viewer@plant.local", "password": "Phase1ViewerPass123"},
            )
            viewer_tok = viewer_tok_body["access_token"]

            s_unassigned, _, _ = _asgi_request(
                app,
                "GET",
                "/api/v1/assets/CNC-001/telemetry/latest",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert s_unassigned == 403

            # Engineer injects OVERHEATING on CNC-001 -> telemetry + alerts + events + audit written
            s_inj, inj_body, _ = _asgi_request(
                app,
                "POST",
                "/api/v1/assets/CNC-001/faults",
                json_body={"fault_scenario": "OVERHEATING", "tick_count": 2},
                headers={"Authorization": f"Bearer {eng_tok}"},
            )
            assert s_inj == 200
            assert inj_body["is_simulated"] is True
            assert inj_body["data_origin"] == "SIMULATED"
            assert inj_body["readings_created"] == 10

            # Admin queries immutable audit logs and verifies full trace with zero secrets
            s_audit, audit_body, _ = _asgi_request(
                app,
                "GET",
                "/api/v1/audit-logs",
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
            assert s_audit == 200
            actions = {item["action"] for item in audit_body["items"]}
            assert {
                "AUTH_LOGIN",
                "AUTH_REGISTER",
                "ADMIN_CREATE_USER",
                "MACHINE_ACCESS_DENIED",
                "SIMULATOR_FAULT_INJECTED",
            } <= actions
            serialized = json.dumps(audit_body)
            for secret in (
                "Phase1AdminPass123",
                "Phase1EngPass123",
                "Phase1ViewerPass123",
                admin_tok,
                eng_tok,
                viewer_tok,
            ):
                assert secret not in serialized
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
