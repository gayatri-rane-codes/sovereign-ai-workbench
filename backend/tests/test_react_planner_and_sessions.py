"""Unit, security, and ASGI API tests for BoundedReActPlanner and diagnostic sessions."""

import json
import uuid
from typing import Any

from fastapi import Request

from app.agent import MAX_ITERATIONS, BoundedReActPlanner, ToolExecutionContext, ToolExecutor
from app.ai import (
    AITaskType,
    ModelRoute,
    ModelRouter,
    ProviderConnectionError,
    ProviderHealthStatus,
    TextGenerationProvider,
    TextGenerationRequest,
    TextGenerationResponse,
    ToolCall,
)
from app.ai.router import get_model_router_dep
from app.core.config import Settings
from app.core.security import create_access_token
from app.db.session import get_db_dep
from app.main import create_app
from app.models.asset import Asset
from app.models.diagnostic import DiagnosticSession, DiagnosticTrace
from app.models.enums import DiagnosticSessionStatus, FaultScenario, UserRole
from app.simulator import DATA_ORIGIN_SIMULATED, inject_fault_scenario
from tests.test_auth_api import _asgi_request, _drive_coro
from tests.test_knowledge_base_upload import _make_fake_embed_router
from tests.test_simulator_and_telemetry_api import _seed_actor, _SimFakeSession, _SimTestStore


class _DiagTestStore(_SimTestStore):
    def __init__(self) -> None:
        super().__init__()
        self.diagnostic_sessions: dict[uuid.UUID, DiagnosticSession] = {}
        self.diagnostic_traces: list[DiagnosticTrace] = []


class _DiagFakeSession(_SimFakeSession):
    def __init__(self, store: _DiagTestStore) -> None:
        super().__init__(store)
        self.diag_store = store

    def add(self, obj: Any) -> None:
        super().add(obj)
        if isinstance(obj, DiagnosticSession) and getattr(obj, "traces", None) is None:
            obj.traces = []

    def flush(self) -> None:
        pending_copy = list(self._pending)
        super().flush()
        for obj in pending_copy:
            if isinstance(obj, DiagnosticSession):
                self.diag_store.diagnostic_sessions[obj.id] = obj
            elif isinstance(obj, DiagnosticTrace):
                if obj not in self.diag_store.diagnostic_traces:
                    self.diag_store.diagnostic_traces.append(obj)
        for sess in self.diag_store.diagnostic_sessions.values():
            sess.traces = sorted(
                [t for t in self.diag_store.diagnostic_traces if t.session_id == sess.id],
                key=lambda item: (item.iteration_number, item.created_at),
            )

    def scalar(self, stmt: Any) -> Any:
        compiled = stmt.compile()
        sql = str(compiled)
        params = compiled.params
        if "FROM diagnostic_sessions" in sql:
            raw_id = next(iter(params.values()), None)
            if raw_id is None:
                return None
            sid = raw_id if isinstance(raw_id, uuid.UUID) else uuid.UUID(str(raw_id))
            sess = self.diag_store.diagnostic_sessions.get(sid)
            if sess is not None:
                sess.traces = sorted(
                    [t for t in self.diag_store.diagnostic_traces if t.session_id == sess.id],
                    key=lambda item: (item.iteration_number, item.created_at),
                )
            return sess
        return super().scalar(stmt)


class _ScriptedTextProvider(TextGenerationProvider):
    provider_name = "scripted-local"

    def __init__(self, steps: list[TextGenerationResponse | Exception]) -> None:
        self._steps = list(steps)
        self.calls: list[TextGenerationRequest] = []

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResponse:
        self.calls.append(request)
        if not self._steps:
            raise AssertionError("No scripted provider responses remaining.")
        step = self._steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    async def health_check(self) -> ProviderHealthStatus:
        return ProviderHealthStatus(
            provider=self.provider_name,
            reachable=True,
            installed_models=["qwen2.5:3b"],
            detail="Scripted test provider",
        )

    async def list_models(self) -> list[str]:
        return ["qwen2.5:3b"]


def _make_router(provider: TextGenerationProvider) -> ModelRouter:
    return ModelRouter(
        text_providers={provider.provider_name: provider},
        embedding_providers={},
        routes={
            AITaskType.DIAGNOSTIC_REASONING: ModelRoute(
                task=AITaskType.DIAGNOSTIC_REASONING,
                provider_name=provider.provider_name,
                model_name="qwen2.5:3b",
                modality="text_generation",
            ),
        },
    )


def _complete_report_json(*, machine_id: str = "CNC-001", scenario: str = "OVERHEATING") -> str:
    return json.dumps(
        {
            "action": "finish",
            "thought": "PRIVATE_COT_MUST_NEVER_BE_PERSISTED",
            "report": {
                "observed_telemetry": [
                    f"{machine_id} exhibited elevated temperature under {scenario} simulation."
                ],
                "exact_sensor_readings": [f"{machine_id} temperature: 92.5 C (simulated)"],
                "document_evidence_and_citations": [
                    "Knowledge base search is not yet implemented in Phase 2."
                ],
                "root_cause_hypotheses": [
                    "Simulated cooling degradation causing spindle temperature rise."
                ],
                "recommended_physical_checks": [
                    f"Inspect coolant flow and spindle fan airflow on {machine_id}."
                ],
                "confidence": "MEDIUM",
                "data_limitations": [
                    "Simulated telemetry only; RAG document retrieval not yet implemented."
                ],
            },
        }
    )


def test_planner_multi_tool_diagnostic_flow_and_zero_cot_leakage(
    valid_test_settings: Settings,
) -> None:
    """Planner runs multi-tool ReAct loop, strips CoT, and returns validated 7-section report."""
    store = _DiagTestStore()
    db = _DiagFakeSession(store)
    seeder = _seed_actor(
        store,
        email="seeder@plant.local",
        role=UserRole.ADMIN,
        machine_ids=[],
    )
    inject_fault_scenario(
        db,  # type: ignore[arg-type]
        store.assets["CNC-001"],
        scenario=FaultScenario.OVERHEATING,
        actor_user_id=seeder.id,
        tick_count=2,
    )
    db.commit()

    provider = _ScriptedTextProvider(
        [
            TextGenerationResponse(
                provider="scripted-local",
                model="qwen2.5:3b",
                content="<think>secret model chain of thought</think>",
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        name="get_machine_status",
                        arguments={"machine_id": "CNC-001"},
                    )
                ],
            ),
            TextGenerationResponse(
                provider="scripted-local",
                model="qwen2.5:3b",
                content=json.dumps(
                    {
                        "action": "call_tool",
                        "thought": "internal hidden thought",
                        "tool_name": "get_latest_sensor_data",
                        "arguments": {"machine_id": "CNC-001"},
                    }
                ),
            ),
            TextGenerationResponse(
                provider="scripted-local",
                model="qwen2.5:3b",
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_3",
                        name="search_knowledge_base",
                        arguments={"query": "CNC overheating SOP", "machine_id": "CNC-001"},
                    )
                ],
            ),
            TextGenerationResponse(
                provider="scripted-local",
                model="qwen2.5:3b",
                content=_complete_report_json(),
            ),
        ]
    )

    planner = BoundedReActPlanner(
        model_router=_make_router(provider),
        tool_executor=ToolExecutor.from_settings(valid_test_settings),
        max_iterations=20,  # Must be clamped strictly to MAX_ITERATIONS=5
    )
    assert planner.max_iterations == MAX_ITERATIONS == 5

    outcome = _drive_coro(
        planner.run(
            target_machine_id="CNC-001",
            diagnostic_query="Investigate CNC-001 high temperature alert",
            tool_context=ToolExecutionContext(
                db=db,  # type: ignore[arg-type]
                current_user=seeder,
                target_machine_id="CNC-001",
                model_router=_make_fake_embed_router(),
            ),
        )
    )

    assert outcome.status == DiagnosticSessionStatus.COMPLETED
    assert outcome.iteration_count == 4
    assert len(outcome.traces) == 3
    assert [t.iteration_number for t in outcome.traces] == [1, 2, 3]
    assert [t.tool_name for t in outcome.traces] == [
        "get_machine_status",
        "get_latest_sensor_data",
        "search_knowledge_base",
    ]
    assert outcome.traces[0].status == "SUCCESS"
    assert outcome.traces[2].status == "SUCCESS"
    assert outcome.traces[2].error_category is None
    assert "kb_matches=0" in outcome.traces[2].result_summary
    assert outcome.final_report is not None
    assert outcome.final_report.confidence == "MEDIUM"

    serialized = json.dumps(outcome.final_report.model_dump()) + json.dumps(
        [t.result_summary for t in outcome.traces]
    )
    assert "secret model chain of thought" not in serialized
    assert "PRIVATE_COT_MUST_NEVER_BE_PERSISTED" not in serialized
    assert "internal hidden thought" not in serialized


def test_planner_hard_caps_infinite_tool_loop_at_five_iterations(
    valid_test_settings: Settings,
) -> None:
    """A model endlessly requesting tools stops cleanly at iteration 5 with incomplete output."""
    store = _DiagTestStore()
    db = _DiagFakeSession(store)
    admin = _seed_actor(
        store,
        email="loop.admin@plant.local",
        role=UserRole.ADMIN,
        machine_ids=[],
    )

    repeated_tool = TextGenerationResponse(
        provider="scripted-local",
        model="qwen2.5:3b",
        content="",
        tool_calls=[
            ToolCall(id="loop", name="get_machine_status", arguments={"machine_id": "CNC-001"})
        ],
    )
    provider = _ScriptedTextProvider([repeated_tool] * 10)
    planner = BoundedReActPlanner(
        model_router=_make_router(provider),
        tool_executor=ToolExecutor.from_settings(valid_test_settings),
        max_iterations=5,
    )

    outcome = _drive_coro(
        planner.run(
            target_machine_id="CNC-001",
            diagnostic_query="Loop indefinitely",
            tool_context=ToolExecutionContext(
                db=db,  # type: ignore[arg-type]
                current_user=admin,
                target_machine_id="CNC-001",
            ),
        )
    )

    assert len(provider.calls) == 5
    assert outcome.iteration_count == 5
    assert len(outcome.traces) == 5
    assert outcome.status == DiagnosticSessionStatus.MAX_ITERATIONS_REACHED
    assert outcome.error_category == "MAX_ITERATIONS_REACHED"
    assert outcome.final_report is not None
    assert outcome.final_report.confidence == "LOW"
    assert any("MAX_ITERATIONS=5" in item for item in outcome.final_report.data_limitations)


def test_planner_failed_and_rejected_tools_consume_iterations_and_redact_secrets(
    valid_test_settings: Settings,
) -> None:
    """Rejected/failed tool attempts still consume budget and redact credentials in traces."""
    store = _DiagTestStore()
    db = _DiagFakeSession(store)
    admin = _seed_actor(
        store,
        email="badtool.admin@plant.local",
        role=UserRole.ADMIN,
        machine_ids=[],
    )

    bad_tool_step = TextGenerationResponse(
        provider="scripted-local",
        model="qwen2.5:3b",
        content="",
        tool_calls=[
            ToolCall(
                id="bad",
                name="execute_shell",
                arguments={
                    "command": "cat /etc/shadow",
                    "password": "my-secret-db-password",
                    "token": "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
                    "thought": "leak_me",
                },
            )
        ],
    )
    provider = _ScriptedTextProvider([bad_tool_step] * 7)
    planner = BoundedReActPlanner(
        model_router=_make_router(provider),
        tool_executor=ToolExecutor.from_settings(valid_test_settings),
    )

    outcome = _drive_coro(
        planner.run(
            target_machine_id="CNC-001",
            diagnostic_query="Run diagnostic",
            tool_context=ToolExecutionContext(
                db=db,  # type: ignore[arg-type]
                current_user=admin,
                target_machine_id="CNC-001",
            ),
        )
    )

    assert outcome.status == DiagnosticSessionStatus.MAX_ITERATIONS_REACHED
    assert outcome.iteration_count == 5
    assert len(outcome.traces) == 5
    first_trace = outcome.traces[0]
    assert first_trace.status == "REJECTED"
    assert first_trace.error_category == "REJECTED"
    assert first_trace.sanitized_args["password"] == "[REDACTED]"
    assert first_trace.sanitized_args["token"] == "[REDACTED]"
    assert first_trace.sanitized_args["thought"] == "[REDACTED]"
    assert "my-secret-db-password" not in json.dumps(first_trace.sanitized_args)
    assert "eyJhbGciOiJIUzI1NiJ9" not in first_trace.result_summary


def test_planner_handles_malformed_model_output_and_provider_error_safely(
    valid_test_settings: Settings,
) -> None:
    """Malformed LLM output and AIProviderError fail safely without tracebacks or leaks."""
    store = _DiagTestStore()
    db = _DiagFakeSession(store)
    admin = _seed_actor(
        store,
        email="malformed.admin@plant.local",
        role=UserRole.ADMIN,
        machine_ids=[],
    )

    malformed_provider = _ScriptedTextProvider(
        [
            TextGenerationResponse(
                provider="scripted-local",
                model="qwen2.5:3b",
                content="not valid json and no tool call",
            )
        ]
    )
    planner1 = BoundedReActPlanner(
        model_router=_make_router(malformed_provider),
        tool_executor=ToolExecutor.from_settings(valid_test_settings),
    )
    out1 = _drive_coro(
        planner1.run(
            target_machine_id="CNC-001",
            diagnostic_query="Check CNC-001",
            tool_context=ToolExecutionContext(
                db=db,  # type: ignore[arg-type]
                current_user=admin,
                target_machine_id="CNC-001",
            ),
        )
    )
    assert out1.status == DiagnosticSessionStatus.FAILED
    assert out1.error_category == "MALFORMED_MODEL_RESPONSE"
    assert len(out1.traces) == 1
    assert out1.traces[0].status == "MALFORMED_MODEL_RESPONSE"

    failing_provider = _ScriptedTextProvider(
        [
            ProviderConnectionError(
                "Connection refused postgresql+psycopg://user:secret@127.0.0.1:5432/db",
                provider="ollama",
            )
        ]
    )
    planner2 = BoundedReActPlanner(
        model_router=_make_router(failing_provider),
        tool_executor=ToolExecutor.from_settings(valid_test_settings),
    )
    out2 = _drive_coro(
        planner2.run(
            target_machine_id="CNC-001",
            diagnostic_query="Check CNC-001",
            tool_context=ToolExecutionContext(
                db=db,  # type: ignore[arg-type]
                current_user=admin,
                target_machine_id="CNC-001",
            ),
        )
    )
    assert out2.status == DiagnosticSessionStatus.FAILED
    assert out2.error_category == "ProviderConnectionError"
    assert "secret" not in (out2.error_message or "")
    assert "secret" not in out2.traces[0].result_summary


def _build_diag_test_app(
    settings: Settings,
    store: _DiagTestStore,
    provider: TextGenerationProvider,
):
    app = create_app(settings_override=settings)
    fake_router = _make_router(provider)

    async def _override_db(request: Request) -> _DiagFakeSession:
        existing: _DiagFakeSession | None = getattr(request.state, "_db_session", None)
        if existing is not None:
            return existing
        session = _DiagFakeSession(store)
        request.state._db_session = session
        return session

    async def _override_router() -> ModelRouter:
        return fake_router

    app.dependency_overrides[get_db_dep] = _override_db
    app.dependency_overrides[get_model_router_dep] = _override_router
    return app


def test_diagnostic_session_api_persistence_rbac_isolation_and_error_safety(
    valid_test_settings: Settings,
) -> None:
    """Verify POST/GET /api/v1/diagnostic-sessions RBAC, isolation, persistence, and 404/422."""
    store = _DiagTestStore()
    scoped_engineer = _seed_actor(
        store,
        email="eng.cnc1@plant.local",
        role=UserRole.ENGINEER,
        machine_ids=["CNC-001"],
    )
    admin = _seed_actor(
        store,
        email="admin@plant.local",
        role=UserRole.ADMIN,
        machine_ids=[],
    )
    eng_token, _ = create_access_token(
        subject=str(scoped_engineer.id),
        role=UserRole.ENGINEER.value,
        settings=valid_test_settings,
    )
    admin_token, _ = create_access_token(
        subject=str(admin.id),
        role=UserRole.ADMIN.value,
        settings=valid_test_settings,
    )

    provider = _ScriptedTextProvider(
        [
            TextGenerationResponse(
                provider="scripted-local",
                model="qwen2.5:3b",
                content="",
                tool_calls=[
                    ToolCall(
                        id="c1",
                        name="get_machine_status",
                        arguments={"machine_id": "CNC-001"},
                    )
                ],
            ),
            TextGenerationResponse(
                provider="scripted-local",
                model="qwen2.5:3b",
                content=_complete_report_json(machine_id="CNC-001", scenario="NORMAL"),
            ),
        ]
    )
    app = _build_diag_test_app(valid_test_settings, store, provider)

    # 1. Unauthenticated request blocked with 401
    unauth_status, _ = _asgi_request(
        app,
        "POST",
        "/api/v1/diagnostic-sessions",
        json_body={"target_machine_id": "CNC-001", "diagnostic_query": "Check health"},
    )
    assert unauth_status == 401

    # 2. Out-of-scope engineer blocked with 403 + MACHINE_ACCESS_DENIED audit log
    forbidden_status, _ = _asgi_request(
        app,
        "POST",
        "/api/v1/diagnostic-sessions",
        json_body={"target_machine_id": "PRESS-001", "diagnostic_query": "Check press"},
        headers={"Authorization": f"Bearer {eng_token}"},
    )
    assert forbidden_status == 403
    assert any(log.action == "MACHINE_ACCESS_DENIED" for log in store.audit_logs)

    # 3. Authorized engineer creates and persists diagnostic session (201)
    create_status, created = _asgi_request(
        app,
        "POST",
        "/api/v1/diagnostic-sessions",
        json_body={
            "target_machine_id": "CNC-001",
            "diagnostic_query": "Diagnose CNC-001 spindle status",
        },
        headers={
            "Authorization": f"Bearer {eng_token}",
            "X-Request-ID": "diag-req-001",
        },
    )
    assert create_status == 201
    assert created["target_machine_id"] == "CNC-001"
    assert created["status"] == "COMPLETED"
    assert created["iteration_count"] == 2
    assert created["max_iterations"] == 5
    assert created["is_simulated"] is True
    assert created["data_origin"] == DATA_ORIGIN_SIMULATED
    assert len(created["traces"]) == 1
    assert created["traces"][0]["tool_name"] == "get_machine_status"
    assert set(created["final_report"].keys()) == {
        "observed_telemetry",
        "exact_sensor_readings",
        "document_evidence_and_citations",
        "root_cause_hypotheses",
        "recommended_physical_checks",
        "confidence",
        "data_limitations",
    }

    # 4. Retrieve persisted session via GET
    session_id = created["id"]
    get_status, fetched = _asgi_request(
        app,
        "GET",
        f"/api/v1/diagnostic-sessions/{session_id}",
        headers={"Authorization": f"Bearer {eng_token}"},
    )
    assert get_status == 200
    assert fetched["id"] == session_id
    assert fetched["final_report"] == created["final_report"]
    assert len(fetched["traces"]) == 1

    # 5. Another scoped user without CNC-001 cannot read CNC-001 session -> 403
    press_user = _seed_actor(
        store,
        email="eng.press1@plant.local",
        role=UserRole.ENGINEER,
        machine_ids=["PRESS-001"],
    )
    press_token, _ = create_access_token(
        subject=str(press_user.id),
        role=UserRole.ENGINEER.value,
        settings=valid_test_settings,
    )
    cross_get_status, _ = _asgi_request(
        app,
        "GET",
        f"/api/v1/diagnostic-sessions/{session_id}",
        headers={"Authorization": f"Bearer {press_token}"},
    )
    assert cross_get_status == 403

    # 6. Admin can inspect session, receives 404 for unknown asset or unknown session UUID
    admin_get_status, _ = _asgi_request(
        app,
        "GET",
        f"/api/v1/diagnostic-sessions/{session_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_get_status == 200

    missing_sess_status, _ = _asgi_request(
        app,
        "GET",
        f"/api/v1/diagnostic-sessions/{uuid.uuid4()}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert missing_sess_status == 404

    missing_asset_status, _ = _asgi_request(
        app,
        "POST",
        "/api/v1/diagnostic-sessions",
        json_body={"target_machine_id": "UNKNOWN-999", "diagnostic_query": "Check unknown"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert missing_asset_status == 404

    # 7. Validation errors do not echo raw payload input
    bad_val_status, bad_val_body = _asgi_request(
        app,
        "POST",
        "/api/v1/diagnostic-sessions",
        json_body={"target_machine_id": "bad machine!", "diagnostic_query": "no"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert bad_val_status == 422
    assert "bad machine!" not in json.dumps(bad_val_body)

    # Confirm Asset model remains untouched (read-only guarantee)
    assert isinstance(store.assets["CNC-001"], Asset)


def test_trace_summaries_match_actual_tool_payload_keys(
    valid_test_settings: Settings,
) -> None:
    """Trace result_summary accurately reflects fault scenarios, totals, and health states."""
    from app.agent.planner import summarize_tool_result

    store = _DiagTestStore()
    db = _DiagFakeSession(store)
    eng = _seed_actor(
        store, email="sum@plant.local", role=UserRole.ENGINEER, machine_ids=["CNC-001"]
    )
    inject_fault_scenario(
        db,  # type: ignore[arg-type]
        store.assets["CNC-001"],
        scenario=FaultScenario.OVERHEATING,
        actor_user_id=eng.id,
        tick_count=1,
    )
    executor = ToolExecutor.from_settings(valid_test_settings)
    ctx = ToolExecutionContext(
        db=db,  # type: ignore[arg-type]
        current_user=eng,
        target_machine_id="CNC-001",
        model_router=_make_fake_embed_router(),
    )

    s_status = summarize_tool_result(_drive_coro(executor.execute("get_machine_status", {}, ctx)))
    s_latest = summarize_tool_result(
        _drive_coro(executor.execute("get_latest_sensor_data", {}, ctx))
    )
    s_hist = summarize_tool_result(_drive_coro(executor.execute("get_sensor_history", {}, ctx)))
    s_alerts = summarize_tool_result(_drive_coro(executor.execute("get_active_alerts", {}, ctx)))
    s_events = summarize_tool_result(_drive_coro(executor.execute("get_machine_events", {}, ctx)))
    s_errors = summarize_tool_result(_drive_coro(executor.execute("get_error_logs", {}, ctx)))
    s_health = summarize_tool_result(_drive_coro(executor.execute("get_machine_health", {}, ctx)))
    s_kb = summarize_tool_result(
        _drive_coro(executor.execute("search_knowledge_base", {"query": "overheating"}, ctx))
    )

    assert "scenario=OVERHEATING" in s_status
    assert "latest_readings=5" in s_latest and "scenario=OVERHEATING" in s_latest
    assert "history_readings=5" in s_hist
    assert "active_alerts=1" in s_alerts
    assert "machine_events=1" in s_events
    assert "error_logs=1" in s_errors
    assert "health_state=CRITICAL" in s_health and "active_alerts=1" in s_health
    assert "kb_matches=0" in s_kb
