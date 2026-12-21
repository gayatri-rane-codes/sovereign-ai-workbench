"""Genuine isolated PostgreSQL tests for Day 6 simulated telemetry and fault injection."""

import json
from collections.abc import Coroutine
from datetime import UTC, datetime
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
from app.models.asset import Asset
from app.models.enums import AlertStatus, UserRole
from app.models.operations import Alert, AuditLog, ErrorLog, MachineEvent, MaintenanceRecord
from app.models.telemetry import TelemetryReading
from app.models.user import User, UserMachineScope

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEMP_DB_NAME = "sovereign_workbench_telemetry_test"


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
def test_simulator_and_telemetry_apis_against_isolated_postgresql() -> None:
    """Verify Day 6 telemetry, fault injection, RBAC, and AuditLog persistence on PostgreSQL."""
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
                    cnc_asset = db.scalar(select(Asset).where(Asset.asset_id == "CNC-001"))
                    assert cnc_asset is not None

                    engineer = User(
                        name="PG Engineer",
                        email="pg.eng@plant.local",
                        department="Machining",
                        role=UserRole.ENGINEER.value,
                        hashed_password=hash_password("EngPgPassword123"),
                        is_active=True,
                    )
                    viewer = User(
                        name="PG Viewer",
                        email="pg.viewer@plant.local",
                        department="Machining",
                        role=UserRole.VIEWER.value,
                        hashed_password=hash_password("ViewerPgPassword123"),
                        is_active=True,
                    )
                    db.add_all([engineer, viewer])
                    db.flush()

                    db.add_all(
                        [
                            UserMachineScope(user_id=engineer.id, asset_id=cnc_asset.id),
                            UserMachineScope(user_id=viewer.id, asset_id=cnc_asset.id),
                            MaintenanceRecord(
                                asset_id=cnc_asset.id,
                                maintenance_type="CALIBRATION",
                                description="[SIMULATED] Quarterly spindle thermal calibration",
                                maintenance_date=datetime.now(tz=UTC),
                                technician="Lead Tech",
                                status="COMPLETED",
                                is_simulated=True,
                            ),
                        ]
                    )
        finally:
            engine.dispose()

        test_settings = Settings(
            _env_file=None,
            APP_NAME="Sovereign AI Workbench Telemetry PG Test",
            APP_ENV="testing",
            JWT_SECRET_KEY="pg-telemetry-test-jwt-secret-key-at-least-32-chars",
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
            _, eng_tok_body = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "pg.eng@plant.local", "password": "EngPgPassword123"},
            )
            _, viewer_tok_body = _asgi_request(
                app,
                "POST",
                "/api/v1/auth/login",
                json_body={"email": "pg.viewer@plant.local", "password": "ViewerPgPassword123"},
            )
            eng_tok = eng_tok_body["access_token"]
            viewer_tok = viewer_tok_body["access_token"]

            # 1. Engineer injects MOTOR_OVERCURRENT (3 ticks = 15 readings) on CNC-001
            s_inj, inj_body = _asgi_request(
                app,
                "POST",
                "/api/v1/assets/CNC-001/faults",
                json_body={"fault_scenario": "MOTOR_OVERCURRENT", "tick_count": 3},
                headers={"Authorization": f"Bearer {eng_tok}"},
            )
            assert s_inj == 200
            assert inj_body["readings_created"] == 15
            assert inj_body["alerts_triggered"] >= 1
            assert inj_body["data_origin"] == "SIMULATED"

            # 2. Engineer blocked from unassigned MOTOR-001
            s_cross, _ = _asgi_request(
                app,
                "GET",
                "/api/v1/assets/MOTOR-001/telemetry/latest",
                headers={"Authorization": f"Bearer {eng_tok}"},
            )
            assert s_cross == 403

            # 3. Viewer blocked from fault injection (403)
            s_view_inj, _ = _asgi_request(
                app,
                "POST",
                "/api/v1/assets/CNC-001/faults/reset",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert s_view_inj == 403

            # 4. Viewer queries all telemetry and operational endpoints on CNC-001
            s_latest, latest_body = _asgi_request(
                app,
                "GET",
                "/api/v1/assets/CNC-001/telemetry/latest",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert s_latest == 200
            assert len(latest_body["readings"]) == 5
            assert latest_body["fault_scenario"] == "MOTOR_OVERCURRENT"

            s_hist, hist_body = _asgi_request(
                app,
                "GET",
                "/api/v1/assets/CNC-001/telemetry/history",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert s_hist == 200
            assert hist_body["total"] == 15

            s_alerts, alerts_body = _asgi_request(
                app,
                "GET",
                "/api/v1/assets/CNC-001/alerts",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert s_alerts == 200 and alerts_body["total"] >= 1

            s_events, events_body = _asgi_request(
                app,
                "GET",
                "/api/v1/assets/CNC-001/events",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert s_events == 200 and events_body["total"] >= 1

            s_errs, errs_body = _asgi_request(
                app,
                "GET",
                "/api/v1/assets/CNC-001/error-logs",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert s_errs == 200 and errs_body["total"] >= 1

            s_maint, maint_body = _asgi_request(
                app,
                "GET",
                "/api/v1/assets/CNC-001/maintenance",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert s_maint == 200 and maint_body["total"] == 1

            # 5. Engineer resets fault to NORMAL and verify DB rows persisted cleanly
            s_reset, reset_body = _asgi_request(
                app,
                "POST",
                "/api/v1/assets/CNC-001/faults/reset",
                headers={"Authorization": f"Bearer {eng_tok}"},
            )
            assert s_reset == 200
            assert reset_body["fault_scenario"] == "NORMAL"
            assert reset_body["alerts_resolved"] >= 1

            with app.state.db_session_factory() as pg_db:
                readings_cnt = int(
                    pg_db.scalar(select(func.count()).select_from(TelemetryReading)) or 0
                )
                active_cnt = int(
                    pg_db.scalar(
                        select(func.count())
                        .select_from(Alert)
                        .where(Alert.status == AlertStatus.ACTIVE.value)
                    )
                    or 0
                )
                events_cnt = int(pg_db.scalar(select(func.count()).select_from(MachineEvent)) or 0)
                err_cnt = int(pg_db.scalar(select(func.count()).select_from(ErrorLog)) or 0)
                audit_actions = set(pg_db.scalars(select(AuditLog.action)))

                assert readings_cnt == 20
                assert active_cnt == 0
                assert events_cnt == 2
                assert err_cnt >= 1
                expected_actions = {
                    "SIMULATOR_FAULT_INJECTED",
                    "SIMULATOR_FAULT_RESET",
                    "MACHINE_ACCESS_DENIED",
                    "RBAC_AUTHORIZATION_DENIED",
                }
                assert expected_actions <= audit_actions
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
