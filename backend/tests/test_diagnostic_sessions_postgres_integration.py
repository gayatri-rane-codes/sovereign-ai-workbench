"""Isolated PostgreSQL + optional live Ollama integration tests for Day 11 sessions."""

import json
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic.config import Config
from psycopg import sql
from sqlalchemy import select

from alembic import command
from app.ai import (
    AITaskType,
    ModelRoute,
    ModelRouter,
    ProviderHealthStatus,
    TextGenerationProvider,
    TextGenerationRequest,
    TextGenerationResponse,
    ToolCall,
)
from app.ai.router import get_model_router_dep
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.db.seed import seed_initial_assets
from app.db.session import create_db_engine, create_session_factory, get_db_dep
from app.main import create_app
from app.models.asset import Asset
from app.models.enums import FaultScenario, UserRole
from app.models.user import User, UserMachineScope
from app.simulator import inject_fault_scenario
from tests.test_router_live_integration import _asgi_request_async

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEMP_DB_NAME = "sovereign_workbench_day11_diag_test"


class _PostgresScriptedProvider(TextGenerationProvider):
    provider_name = "pg-test-local"

    def __init__(self, responses: list[TextGenerationResponse]) -> None:
        self._responses = list(responses)

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResponse:
        return self._responses.pop(0)

    async def health_check(self) -> ProviderHealthStatus:
        return ProviderHealthStatus(
            provider=self.provider_name,
            base_url="http://127.0.0.1:11434",
            reachable=True,
            installed_models=["qwen2.5:3b"],
            detail="OK",
        )

    async def list_models(self) -> list[str]:
        return ["qwen2.5:3b"]


@pytest.mark.postgres
async def test_diagnostic_sessions_clean_migration_and_postgresql_persistence() -> None:
    """Verify 0002 migration lifecycle and full POST/GET persistence in real PostgreSQL."""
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
        command.downgrade(alembic_cfg, "0001_initial_schema")
        command.upgrade(alembic_cfg, "head")

        engine = create_db_engine(test_db_url)
        session_factory = create_session_factory(engine)
        try:
            with session_factory() as db:
                with db.begin():
                    seed_initial_assets(db)
                    engineer = User(
                        name="Day11 Postgres Engineer",
                        email="day11.eng@plant.local",
                        department="Machining",
                        role=UserRole.ENGINEER.value,
                        hashed_password=hash_password("Day11PostgresPass!1"),
                        is_active=True,
                    )
                    db.add(engineer)
                    db.flush()
                    cnc_asset = db.scalar(select(Asset).where(Asset.asset_id == "CNC-001"))
                    assert cnc_asset is not None
                    db.add(UserMachineScope(user_id=engineer.id, asset_id=cnc_asset.id))
                    engineer_id = engineer.id
                cnc_asset = db.scalar(select(Asset).where(Asset.asset_id == "CNC-001"))
                assert cnc_asset is not None
                inject_fault_scenario(
                    db,
                    cnc_asset,
                    scenario=FaultScenario.OVERHEATING,
                    actor_user_id=engineer_id,
                    tick_count=2,
                )

            app_settings = base_settings.model_copy(
                update={
                    "DATABASE_URL": base_settings.DATABASE_URL.get_secret_value().rsplit("/", 1)[0]
                    + f"/{TEMP_DB_NAME}"
                }
            )
            token, _ = create_access_token(
                subject=str(engineer_id),
                role=UserRole.ENGINEER.value,
                settings=app_settings,
            )
            provider = _PostgresScriptedProvider(
                [
                    TextGenerationResponse(
                        provider="pg-test-local",
                        model="qwen2.5:3b",
                        content="<think>internal</think>",
                        tool_calls=[
                            ToolCall(
                                id="step1",
                                name="get_latest_sensor_data",
                                arguments={"machine_id": "CNC-001"},
                            )
                        ],
                    ),
                    TextGenerationResponse(
                        provider="pg-test-local",
                        model="qwen2.5:3b",
                        content=json.dumps(
                            {
                                "action": "finish",
                                "report": {
                                    "observed_telemetry": [
                                        "CNC-001 reported simulated OVERHEATING condition."
                                    ],
                                    "exact_sensor_readings": [
                                        "CNC-001 temperature above normal threshold (simulated)."
                                    ],
                                    "document_evidence_and_citations": [
                                        "Knowledge base search is not yet implemented."
                                    ],
                                    "root_cause_hypotheses": [
                                        "Simulated overheating fault scenario active."
                                    ],
                                    "recommended_physical_checks": [
                                        "Inspect coolant level and spindle fans on CNC-001."
                                    ],
                                    "confidence": "MEDIUM",
                                    "data_limitations": [
                                        "Simulated telemetry; RAG search pending Phase 3."
                                    ],
                                },
                            }
                        ),
                    ),
                ]
            )
            router = ModelRouter(
                text_providers={provider.provider_name: provider},
                embedding_providers={},
                routes={
                    AITaskType.DIAGNOSTIC_REASONING: ModelRoute(
                        task=AITaskType.DIAGNOSTIC_REASONING,
                        provider_name=provider.provider_name,
                        model_name="qwen2.5:3b",
                        modality="text_generation",
                    )
                },
            )

            app = create_app(settings_override=app_settings)

            def _override_db() -> Any:
                with session_factory() as db_sess:
                    yield db_sess

            async def _override_router() -> ModelRouter:
                return router

            app.dependency_overrides[get_db_dep] = _override_db
            app.dependency_overrides[get_model_router_dep] = _override_router

            post_status, created = await _asgi_request_async(
                app,
                "POST",
                "/api/v1/diagnostic-sessions",
                json_body={
                    "target_machine_id": "CNC-001",
                    "diagnostic_query": "Inspect CNC-001 simulated overheating",
                },
                headers={"Authorization": f"Bearer {token}"},
            )
            assert post_status == 201
            session_id = uuid.UUID(created["id"])

            get_status, fetched = await _asgi_request_async(
                app,
                "GET",
                f"/api/v1/diagnostic-sessions/{session_id}",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert get_status == 200
            assert fetched["status"] == "COMPLETED"
            assert fetched["iteration_count"] == 2
            assert len(fetched["traces"]) == 1
            assert fetched["traces"][0]["tool_name"] == "get_latest_sensor_data"
            assert "internal" not in json.dumps(fetched)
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
async def test_bounded_planner_live_ollama_and_postgresql_e2e() -> None:
    """Exercise BoundedReActPlanner against real local Ollama qwen2.5:3b and PostgreSQL."""
    base_settings = Settings()
    live_temp_db = "sovereign_workbench_day11_ollama_test"
    admin_dsn = (
        f"postgresql://{base_settings.POSTGRES_USER}:"
        f"{base_settings.POSTGRES_PASSWORD.get_secret_value()}"
        f"@{base_settings.POSTGRES_HOST}:{base_settings.POSTGRES_PORT}/{base_settings.POSTGRES_DB}"
    )
    test_db_url = (
        f"postgresql+psycopg://{base_settings.POSTGRES_USER}:"
        f"{base_settings.POSTGRES_PASSWORD.get_secret_value()}"
        f"@{base_settings.POSTGRES_HOST}:{base_settings.POSTGRES_PORT}/{live_temp_db}"
    )

    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(live_temp_db))
        )
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(live_temp_db)))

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
                    admin = User(
                        name="Live Ollama Admin",
                        email="live.admin@plant.local",
                        department="Operations",
                        role=UserRole.ADMIN.value,
                        hashed_password=hash_password("LiveAdminPass!1"),
                        is_active=True,
                    )
                    db.add(admin)
                    db.flush()
                    cnc_asset = db.scalar(select(Asset).where(Asset.asset_id == "CNC-001"))
                    assert cnc_asset is not None
                    admin_id = admin.id
                cnc_asset = db.scalar(select(Asset).where(Asset.asset_id == "CNC-001"))
                assert cnc_asset is not None
                inject_fault_scenario(
                    db,
                    cnc_asset,
                    scenario=FaultScenario.OVERHEATING,
                    actor_user_id=admin_id,
                    tick_count=2,
                )

            app_settings = base_settings.model_copy(update={"DATABASE_URL": test_db_url})
            token, _ = create_access_token(
                subject=str(admin_id),
                role=UserRole.ADMIN.value,
                settings=app_settings,
            )
            app = create_app(settings_override=app_settings)
            live_router = ModelRouter.from_settings(app_settings)

            def _override_db() -> Any:
                with session_factory() as db_sess:
                    yield db_sess

            async def _override_router() -> ModelRouter:
                return live_router

            app.dependency_overrides[get_db_dep] = _override_db
            app.dependency_overrides[get_model_router_dep] = _override_router

            post_status, created = await _asgi_request_async(
                app,
                "POST",
                "/api/v1/diagnostic-sessions",
                json_body={
                    "target_machine_id": "CNC-001",
                    "diagnostic_query": (
                        "Check CNC-001 status and latest sensor data using diagnostic tools, "
                        "then output the final JSON diagnostic report."
                    ),
                },
                headers={"Authorization": f"Bearer {token}"},
            )
            assert post_status == 201
            assert 1 <= created["iteration_count"] <= 5
            assert created["max_iterations"] == 5
            assert created["status"] in {"COMPLETED", "MAX_ITERATIONS_REACHED", "FAILED"}
            assert created["is_simulated"] is True
        finally:
            engine.dispose()
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(live_temp_db)
                )
            )
