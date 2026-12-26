"""Isolated PostgreSQL integration tests for Day 12 RBAC tool execution and audits."""

import json
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic.config import Config
from psycopg import sql
from sqlalchemy import select

from alembic import command
from app.agent import ToolExecutionContext, ToolExecutionStatus, ToolExecutor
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
from app.models.operations import AuditLog
from app.models.user import User, UserMachineScope
from app.simulator import inject_fault_scenario
from tests.test_router_live_integration import _asgi_request_async

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEMP_DB_NAME = "sovereign_workbench_day12_rbac_test"


class _Day12PgScriptedProvider(TextGenerationProvider):
    provider_name = "day12-pg-local"

    def __init__(self, responses: list[TextGenerationResponse]) -> None:
        self._responses = list(responses)

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResponse:
        return self._responses.pop(0)

    async def health_check(self) -> ProviderHealthStatus:
        return ProviderHealthStatus(
            provider=self.provider_name,
            reachable=True,
            installed_models=["qwen2.5:3b"],
            detail="OK",
        )

    async def list_models(self) -> list[str]:
        return ["qwen2.5:3b"]


@pytest.mark.postgres
async def test_day12_rbac_tool_isolation_and_audit_persistence_in_postgresql() -> None:
    """Verify PostgreSQL persistence of tool execution/denial audits and machine isolation."""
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

        engine = create_db_engine(test_db_url)
        session_factory = create_session_factory(engine)
        try:
            with session_factory() as db:
                with db.begin():
                    seed_initial_assets(db)
                    engineer = User(
                        name="Day12 Scoped Engineer",
                        email="day12.eng@plant.local",
                        department="Machining",
                        role=UserRole.ENGINEER.value,
                        hashed_password=hash_password("Day12PostgresPass!1"),
                        is_active=True,
                    )
                    db.add(engineer)
                    db.flush()
                    cnc_asset = db.scalar(select(Asset).where(Asset.asset_id == "CNC-001"))
                    assert cnc_asset is not None
                    db.add(UserMachineScope(user_id=engineer.id, asset_id=cnc_asset.id))
                    engineer_id = engineer.id

                cnc_for_fault = db.scalar(select(Asset).where(Asset.asset_id == "CNC-001"))
                assert cnc_for_fault is not None
                inject_fault_scenario(
                    db,
                    cnc_for_fault,
                    scenario=FaultScenario.OVERHEATING,
                    actor_user_id=engineer_id,
                    tick_count=2,
                )

            app_settings = base_settings.model_copy(update={"DATABASE_URL": test_db_url})
            executor = ToolExecutor.from_settings(app_settings)

            # 1. Direct ToolExecutor check with freshly queried User (SQL scope fallback)
            # Unauthorized PRESS-001 target -> REJECTED + AGENT_TOOL_MACHINE_DENIED row
            with session_factory() as tool_db:
                fresh_eng = tool_db.scalar(select(User).where(User.id == engineer_id))
                assert fresh_eng is not None
                denied_res = await executor.execute(
                    "get_machine_status",
                    {"machine_id": "PRESS-001"},
                    ToolExecutionContext(
                        db=tool_db,
                        current_user=fresh_eng,
                        target_machine_id="PRESS-001",
                    ),
                )
                assert denied_res.status == ToolExecutionStatus.REJECTED

            # 2. End-to-end diagnostic session where LLM tries to override CNC-001 -> PRESS-001
            token, _ = create_access_token(
                subject=str(engineer_id),
                role=UserRole.ENGINEER.value,
                settings=app_settings,
            )
            provider = _Day12PgScriptedProvider(
                [
                    TextGenerationResponse(
                        provider="day12-pg-local",
                        model="qwen2.5:3b",
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="override_step",
                                name="get_machine_status",
                                arguments={"machine_id": "PRESS-001"},
                            )
                        ],
                    ),
                    TextGenerationResponse(
                        provider="day12-pg-local",
                        model="qwen2.5:3b",
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="ok_step",
                                name="get_machine_status",
                                arguments={"machine_id": "CNC-001"},
                            )
                        ],
                    ),
                    TextGenerationResponse(
                        provider="day12-pg-local",
                        model="qwen2.5:3b",
                        content=json.dumps(
                            {
                                "action": "finish",
                                "report": {
                                    "observed_telemetry": ["CNC-001 running OVERHEATING profile."],
                                    "exact_sensor_readings": ["CNC-001 temperature elevated."],
                                    "document_evidence_and_citations": [
                                        "Knowledge base not implemented yet."
                                    ],
                                    "root_cause_hypotheses": ["Simulated overheating scenario."],
                                    "recommended_physical_checks": ["Check spindle coolant flow."],
                                    "confidence": "MEDIUM",
                                    "data_limitations": ["Simulated telemetry only."],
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
                    "diagnostic_query": "Diagnose CNC-001 and verify machine isolation",
                },
                headers={"Authorization": f"Bearer {token}"},
            )
            assert post_status == 201
            assert created["status"] == "COMPLETED"
            assert created["traces"][0]["status"] == "REJECTED"
            assert created["traces"][1]["status"] == "SUCCESS"

            # Verify PostgreSQL audit_logs recorded all denials and executions cleanly
            with session_factory() as verify_db:
                audits = list(
                    verify_db.scalars(select(AuditLog).order_by(AuditLog.created_at.asc()))
                )
                actions = [(a.action, a.outcome, a.resource_id) for a in audits]
                assert ("AGENT_TOOL_MACHINE_DENIED", "DENIED", "PRESS-001") in actions
                assert ("AGENT_TOOL_MACHINE_OVERRIDE_BLOCKED", "DENIED", "PRESS-001") in actions
                assert ("AGENT_TOOL_EXECUTED", "SUCCESS", "get_machine_status") in actions
                assert (
                    "DIAGNOSTIC_SESSION_EXECUTED",
                    "SUCCESS",
                    str(created["id"]),
                ) in actions
        finally:
            engine.dispose()
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(TEMP_DB_NAME)
                )
            )
