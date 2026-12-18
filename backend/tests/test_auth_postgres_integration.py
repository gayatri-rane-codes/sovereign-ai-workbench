"""Genuine PostgreSQL integration tests for Day 4 authentication and RBAC.

Uses a dedicated disposable PostgreSQL database (`sovereign_workbench_auth_test`)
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
from sqlalchemy import select, text

from alembic import command
from app.core.config import Settings
from app.core.security import hash_password
from app.db.seed import seed_initial_assets
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.enums import UserRole
from app.models.user import User

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEMP_DB_NAME = "sovereign_workbench_auth_test"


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
def test_auth_rbac_end_to_end_against_isolated_postgresql() -> None:
    """Verify registration, Argon2id storage, login, /me, RBAC, and scopes on PostgreSQL."""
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
                            name="Integration Admin",
                            email="int.admin@plant.local",
                            department="Security",
                            role=UserRole.ADMIN.value,
                            hashed_password=hash_password("AdminIntegration123"),
                            is_active=True,
                        )
                    )
        finally:
            engine.dispose()

        test_settings = Settings(
            _env_file=None,
            APP_NAME="Sovereign AI Workbench PG Test",
            APP_ENV="testing",
            JWT_SECRET_KEY="pg-integration-test-jwt-secret-key-at-least-32-chars",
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
            # 1. Public register persists Argon2id hash and defaults to VIEWER
            reg_status, reg_body = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/register",
                json_body={
                    "name": "PG Viewer",
                    "email": "pg.viewer@plant.local",
                    "department": "Machining",
                    "password": "ViewerPgPassword123",
                },
            )
            assert reg_status == 201
            assert reg_body["role"] == "VIEWER"
            assert "hashed_password" not in reg_body

            # 2. Verify raw PostgreSQL row contains Argon2id hash (never plaintext)
            with app.state.db_session_factory() as verify_db:
                row = verify_db.scalar(select(User).where(User.email == "pg.viewer@plant.local"))
                assert row is not None
                assert row.hashed_password.startswith("$argon2id$")
                assert "ViewerPgPassword123" not in row.hashed_password
                ext = verify_db.execute(
                    text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
                ).scalar()
                assert ext == "vector"

            # 3. Login & /me
            login_status, token_body = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "pg.viewer@plant.local", "password": "ViewerPgPassword123"},
            )
            assert login_status == 200
            viewer_tok = token_body["access_token"]

            me_status, me_body = _asgi_request(
                app,
                "GET",
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert me_status == 200
            assert me_body["email"] == "pg.viewer@plant.local"

            # 4. Admin assigns CNC-001 to viewer; viewer accesses CNC-001 but is denied PUMP-001
            _, admin_tok_body = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "int.admin@plant.local", "password": "AdminIntegration123"},
            )
            admin_tok = admin_tok_body["access_token"]

            assign_status, assign_body = _asgi_request(
                app,
                "PUT",
                f"/api/v1/admin/users/{reg_body['id']}/machines",
                json_body={"machine_ids": ["CNC-001"]},
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
            assert assign_status == 200
            assert assign_body["assigned_machines"] == ["CNC-001"]

            ok_asset, _ = _asgi_request(
                app,
                "GET",
                "/api/v1/assets/CNC-001",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            denied_asset, _ = _asgi_request(
                app,
                "GET",
                "/api/v1/assets/PUMP-001",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert ok_asset == 200
            assert denied_asset == 403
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
