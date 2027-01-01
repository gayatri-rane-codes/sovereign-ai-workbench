"""Isolated PostgreSQL integration tests for Day 10 read-only tools and timeouts."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic.config import Config
from psycopg import sql
from sqlalchemy import select

from alembic import command
from app.agent import (
    GetMachineStatusInput,
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionStatus,
    ToolExecutor,
    ToolHandlerOutput,
    ToolRegistry,
)
from app.core.config import Settings
from app.core.security import hash_password
from app.db.seed import seed_initial_assets
from app.db.session import create_db_engine, create_session_factory
from app.models.asset import Asset
from app.models.enums import FaultScenario, UserRole
from app.models.operations import MaintenanceRecord
from app.models.user import User
from app.simulator import inject_fault_scenario
from tests.test_knowledge_base_upload import _make_fake_embed_router

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEMP_DB_NAME = "sovereign_workbench_agent_tools_test"


@pytest.mark.postgres
def test_nine_tools_against_postgresql_and_real_asyncio_timeout() -> None:
    """Verify all 9 tools against PostgreSQL records and genuine asyncio.wait_for timeout."""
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
                    engineer = User(
                        name="Tool Test Engineer",
                        email="tool.eng@plant.local",
                        department="Machining",
                        role=UserRole.ENGINEER.value,
                        hashed_password=hash_password("ToolEngPassword123"),
                        is_active=True,
                    )
                    db.add(engineer)
                    db.flush()
                    engineer_id = engineer.id

                    cnc_asset = db.scalar(select(Asset).where(Asset.asset_id == "CNC-001"))
                    assert cnc_asset is not None
                    from app.models.user import UserMachineScope

                    db.add(UserMachineScope(user_id=engineer_id, asset_id=cnc_asset.id))
                    db.add(
                        MaintenanceRecord(
                            asset_id=cnc_asset.id,
                            maintenance_type="BEARING_INSPECTION",
                            description="[SIMULATED] Inspected spindle thermal sensor",
                            maintenance_date=datetime.now(tz=UTC),
                            technician="Lead Tech",
                            status="COMPLETED",
                            is_simulated=True,
                        )
                    )

                cnc_for_fault = db.scalar(select(Asset).where(Asset.asset_id == "CNC-001"))
                assert cnc_for_fault is not None
                inject_fault_scenario(
                    db,
                    cnc_for_fault,
                    scenario=FaultScenario.COMBINED_OVERHEATING_VIBRATION,
                    actor_user_id=engineer_id,
                    tick_count=2,
                )

            executor = ToolExecutor.from_settings(base_settings)

            async def _exercise_pg_and_timeout() -> None:
                with session_factory() as read_db:
                    bound_engineer = read_db.scalar(select(User).where(User.id == engineer_id))
                    assert bound_engineer is not None
                    ctx = ToolExecutionContext(
                        db=read_db,
                        current_user=bound_engineer,
                        target_machine_id="CNC-001",
                        model_router=_make_fake_embed_router(),
                    )

                    r_status = await executor.execute(
                        "get_machine_status", {"machine_id": "CNC-001"}, ctx
                    )
                    r_latest = await executor.execute(
                        "get_latest_sensor_data", {"machine_id": "CNC-001"}, ctx
                    )
                    r_hist = await executor.execute(
                        "get_sensor_history", {"machine_id": "CNC-001", "limit": 10}, ctx
                    )
                    r_alerts = await executor.execute(
                        "get_active_alerts", {"machine_id": "CNC-001"}, ctx
                    )
                    r_events = await executor.execute(
                        "get_machine_events", {"machine_id": "CNC-001"}, ctx
                    )
                    r_errors = await executor.execute(
                        "get_error_logs", {"machine_id": "CNC-001"}, ctx
                    )
                    r_maint = await executor.execute(
                        "get_maintenance_history", {"machine_id": "CNC-001"}, ctx
                    )
                    r_health = await executor.execute(
                        "get_machine_health", {"machine_id": "CNC-001"}, ctx
                    )
                    r_kb = await executor.execute(
                        "search_knowledge_base",
                        {"query": "high vibration troubleshooting", "machine_id": "CNC-001"},
                        ctx,
                    )

                for res in (
                    r_status,
                    r_latest,
                    r_hist,
                    r_alerts,
                    r_events,
                    r_errors,
                    r_maint,
                    r_health,
                ):
                    assert res.status == ToolExecutionStatus.SUCCESS
                    assert res.is_simulated is True
                    assert res.data_origin == "SIMULATED"
                    assert res.data is not None

                assert r_status.data["fault_scenario"] == "COMBINED_OVERHEATING_VIBRATION"
                assert len(r_latest.data["readings"]) == 5
                assert r_hist.data["total"] == 10
                assert r_alerts.data["total"] >= 2
                assert r_events.data["total"] >= 1
                assert r_errors.data["total"] >= 2
                assert r_maint.data["total"] == 1
                assert r_health.data["health_state"] == "CRITICAL"

                assert r_kb.status == ToolExecutionStatus.SUCCESS
                assert r_kb.data is not None and r_kb.data["implemented"] is True
                assert r_kb.data["results"] == []

                # Genuine asyncio.wait_for timeout preemption check
                async def _slow_handler(_db: Any, _args: Any) -> ToolHandlerOutput:
                    await asyncio.sleep(1.5)
                    return ToolHandlerOutput(data={"ok": True})

                slow_reg = ToolRegistry()
                slow_reg.register(
                    ToolDefinition(
                        name="get_machine_status",
                        description="slow timeout test",
                        args_schema=GetMachineStatusInput,
                        handler=_slow_handler,
                    )
                )
                slow_exec = ToolExecutor(registry=slow_reg, default_timeout_seconds=0.05)
                with session_factory() as slow_db:
                    bound_slow_user = slow_db.scalar(select(User).where(User.id == engineer_id))
                    assert bound_slow_user is not None
                    r_timeout = await slow_exec.execute(
                        "get_machine_status",
                        {"machine_id": "CNC-001"},
                        ToolExecutionContext(
                            db=slow_db,
                            current_user=bound_slow_user,
                            target_machine_id="CNC-001",
                            timeout_seconds=0.05,
                        ),
                    )
                assert r_timeout.status == ToolExecutionStatus.TIMEOUT
                assert r_timeout.execution_time_ms < 1000.0

            asyncio.run(_exercise_pg_and_timeout())
        finally:
            engine.dispose()
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (TEMP_DB_NAME,),
            )
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(TEMP_DB_NAME)))
