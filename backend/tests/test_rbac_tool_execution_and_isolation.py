"""Day 12 security tests: RBAC-aware ToolExecutor, machine locking, and audit records."""

import json
import uuid
from typing import Any

import pytest

from app.agent import (
    BoundedReActPlanner,
    GetMachineStatusInput,
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionStatus,
    ToolExecutor,
    ToolHandlerOutput,
    ToolRegistry,
)
from app.ai import TextGenerationResponse, ToolCall
from app.core.config import Settings
from app.core.rbac import Capability
from app.core.security import create_access_token
from app.models.enums import FaultScenario, UserRole
from app.simulator import inject_fault_scenario
from tests.test_auth_api import _asgi_request, _drive_coro
from tests.test_knowledge_base_upload import _make_fake_embed_router
from tests.test_react_planner_and_sessions import (
    _build_diag_test_app,
    _complete_report_json,
    _DiagFakeSession,
    _DiagTestStore,
    _make_router,
    _ScriptedTextProvider,
)
from tests.test_simulator_and_telemetry_api import _seed_actor


def test_tool_executor_fails_closed_without_active_user_or_valid_target_machine(
    valid_test_settings: Settings,
) -> None:
    """Executor rejects missing, inactive, invalid-role users and missing target_machine_id."""
    store = _DiagTestStore()
    db = _DiagFakeSession(store)
    executor = ToolExecutor.from_settings(valid_test_settings)

    # 1. Missing current_user -> REJECTED + DENIED audit log
    r_no_user = _drive_coro(
        executor.execute(
            "get_machine_status",
            {"machine_id": "CNC-001"},
            ToolExecutionContext(db=db, current_user=None, target_machine_id="CNC-001"),  # type: ignore[arg-type]
        )
    )
    assert r_no_user.status == ToolExecutionStatus.REJECTED

    # 2. Inactive user -> REJECTED + DENIED audit log
    inactive_user = _seed_actor(
        store,
        email="inactive@plant.local",
        role=UserRole.ENGINEER,
        machine_ids=["CNC-001"],
    )
    inactive_user.is_active = False
    r_inactive = _drive_coro(
        executor.execute(
            "get_machine_status",
            {"machine_id": "CNC-001"},
            ToolExecutionContext(db=db, current_user=inactive_user, target_machine_id="CNC-001"),  # type: ignore[arg-type]
        )
    )
    assert r_inactive.status == ToolExecutionStatus.REJECTED

    # 3. Unknown/corrupted role without RBAC diagnostic permission -> REJECTED
    bad_role_user = _seed_actor(
        store,
        email="unknownrole@plant.local",
        role=UserRole.VIEWER,
        machine_ids=["CNC-001"],
    )
    bad_role_user.role = "CONTRACTOR"
    r_bad_role = _drive_coro(
        executor.execute(
            "get_machine_status",
            {"machine_id": "CNC-001"},
            ToolExecutionContext(db=db, current_user=bad_role_user, target_machine_id="CNC-001"),  # type: ignore[arg-type]
        )
    )
    assert r_bad_role.status == ToolExecutionStatus.REJECTED

    # 4. Missing or invalid server target_machine_id -> REJECTED
    valid_eng = _seed_actor(
        store,
        email="valid.eng@plant.local",
        role=UserRole.ENGINEER,
        machine_ids=["CNC-001"],
    )
    r_no_target = _drive_coro(
        executor.execute(
            "get_machine_status",
            {"machine_id": "CNC-001"},
            ToolExecutionContext(db=db, current_user=valid_eng, target_machine_id=None),  # type: ignore[arg-type]
        )
    )
    assert r_no_target.status == ToolExecutionStatus.REJECTED

    r_bad_target = _drive_coro(
        executor.execute(
            "get_machine_status",
            {"machine_id": "CNC-001"},
            ToolExecutionContext(db=db, current_user=valid_eng, target_machine_id="../bad"),  # type: ignore[arg-type]
        )
    )
    assert r_bad_target.status == ToolExecutionStatus.REJECTED

    denied_audits = [a for a in store.audit_logs if a.action == "AGENT_TOOL_EXECUTION_DENIED"]
    assert len(denied_audits) == 5
    assert all(a.outcome == "DENIED" for a in denied_audits)


def test_llm_cannot_override_machine_id_or_bypass_user_machine_scope(
    valid_test_settings: Settings,
) -> None:
    """Neither a multi-machine user nor an admin session allows LLM machine_id pivoting."""
    store = _DiagTestStore()
    db = _DiagFakeSession(store)
    admin = _seed_actor(store, email="admin@plant.local", role=UserRole.ADMIN, machine_ids=[])
    inject_fault_scenario(
        db,  # type: ignore[arg-type]
        store.assets["CNC-001"],
        scenario=FaultScenario.OVERHEATING,
        actor_user_id=admin.id,
        tick_count=1,
    )
    inject_fault_scenario(
        db,  # type: ignore[arg-type]
        store.assets["PRESS-001"],
        scenario=FaultScenario.LOW_PRESSURE,
        actor_user_id=admin.id,
        tick_count=1,
    )

    executor = ToolExecutor.from_settings(valid_test_settings)
    cnc_only_viewer = _seed_actor(
        store,
        email="viewer.cnc1@plant.local",
        role=UserRole.VIEWER,
        machine_ids=["CNC-001"],
    )
    both_machines_eng = _seed_actor(
        store,
        email="eng.multi@plant.local",
        role=UserRole.ENGINEER,
        machine_ids=["CNC-001", "PRESS-001"],
    )

    # 1. Unauthorized target machine blocked at ToolExecutor boundary
    r_unauth_target = _drive_coro(
        executor.execute(
            "get_machine_status",
            {"machine_id": "PRESS-001"},
            ToolExecutionContext(
                db=db,  # type: ignore[arg-type]
                current_user=cnc_only_viewer,
                target_machine_id="PRESS-001",
            ),
        )
    )
    assert r_unauth_target.status == ToolExecutionStatus.REJECTED
    assert r_unauth_target.data is None
    assert any(
        log.action == "AGENT_TOOL_MACHINE_DENIED"
        and log.resource_id == "PRESS-001"
        and log.outcome == "DENIED"
        and log.user_id == cnc_only_viewer.id
        for log in store.audit_logs
    )

    # 2. LLM tries to override target_machine_id="CNC-001" to "PRESS-001" across tools
    # Even for an ENGINEER with access to both machines or an ADMIN, session lock blocks pivot!
    session_uuid = uuid.uuid4()
    locked_ctx_eng = ToolExecutionContext(
        db=db,  # type: ignore[arg-type]
        current_user=both_machines_eng,
        target_machine_id="CNC-001",
        session_id=session_uuid,
        model_router=_make_fake_embed_router(),
    )
    for tool_name, args in (
        ("get_machine_status", {"machine_id": "PRESS-001"}),
        ("get_latest_sensor_data", {"machine_id": "PRESS-001"}),
        ("get_sensor_history", {"machine_id": "MOTOR-001"}),
        ("get_active_alerts", {"machine_id": "PRESS-001"}),
        ("search_knowledge_base", {"query": "press relief valve", "machine_id": "PRESS-001"}),
    ):
        res = _drive_coro(executor.execute(tool_name, args, locked_ctx_eng))
        assert res.status == ToolExecutionStatus.REJECTED
        assert res.data is None

    # 3. Omitting machine_id defaults safely to server-locked target_machine_id ("CNC-001")
    r_omitted = _drive_coro(executor.execute("get_machine_status", {}, locked_ctx_eng))
    assert r_omitted.status == ToolExecutionStatus.SUCCESS
    assert r_omitted.data is not None
    assert r_omitted.data["machine_id"] == "CNC-001"

    r_kb_omitted = _drive_coro(
        executor.execute(
            "search_knowledge_base",
            {"query": "spindle cooling check"},
            locked_ctx_eng,
        )
    )
    assert r_kb_omitted.status == ToolExecutionStatus.SUCCESS
    assert r_kb_omitted.data is not None
    assert r_kb_omitted.data["implemented"] is True
    assert r_kb_omitted.data["machine_id"] == "CNC-001"

    override_audits = [
        a for a in store.audit_logs if a.action == "AGENT_TOOL_MACHINE_OVERRIDE_BLOCKED"
    ]
    assert len(override_audits) == 5
    assert all(
        a.outcome == "DENIED"
        and a.metadata_json is not None
        and a.metadata_json.get("bound_target_machine_id") == "CNC-001"
        and a.metadata_json.get("session_id") == str(session_uuid)
        for a in override_audits
    )


def test_per_tool_rbac_capability_and_full_outcome_auditing(
    valid_test_settings: Settings,
) -> None:
    """Executor enforces per-tool capabilities and audits every execution & denial safely."""
    store = _DiagTestStore()
    db = _DiagFakeSession(store)
    viewer = _seed_actor(
        store,
        email="viewer.rbac@plant.local",
        role=UserRole.VIEWER,
        machine_ids=["CNC-001"],
    )
    admin = _seed_actor(
        store,
        email="admin.rbac@plant.local",
        role=UserRole.ADMIN,
        machine_ids=[],
    )

    async def _privileged_handler(_db: Any, _args: Any) -> ToolHandlerOutput:
        return ToolHandlerOutput(data={"machine_id": "CNC-001", "admin_only": True})

    custom_reg = ToolRegistry()
    custom_reg.register(
        ToolDefinition(
            name="get_machine_status",
            description="Restricted capability test tool",
            args_schema=GetMachineStatusInput,
            handler=_privileged_handler,
            required_capability=Capability.MANAGE_USERS_AND_SCOPES,
        )
    )
    executor = ToolExecutor.from_settings(valid_test_settings, registry=custom_reg)

    # 1. VIEWER lacks MANAGE_USERS_AND_SCOPES -> REJECTED + audited DENIED
    r_denied = _drive_coro(
        executor.execute(
            "get_machine_status",
            {"machine_id": "CNC-001"},
            ToolExecutionContext(
                db=db,  # type: ignore[arg-type]
                current_user=viewer,
                target_machine_id="CNC-001",
            ),
        )
    )
    assert r_denied.status == ToolExecutionStatus.REJECTED

    # 2. ADMIN holds MANAGE_USERS_AND_SCOPES -> SUCCESS + audited SUCCESS
    r_allowed = _drive_coro(
        executor.execute(
            "get_machine_status",
            {"machine_id": "CNC-001"},
            ToolExecutionContext(
                db=db,  # type: ignore[arg-type]
                current_user=admin,
                target_machine_id="CNC-001",
            ),
        )
    )
    assert r_allowed.status == ToolExecutionStatus.SUCCESS
    assert any(
        a.action == "AGENT_TOOL_EXECUTED"
        and a.outcome == "SUCCESS"
        and a.resource_id == "get_machine_status"
        and a.user_id == admin.id
        for a in store.audit_logs
    )


def test_planner_and_api_block_llm_cross_machine_pivot_end_to_end(
    valid_test_settings: Settings,
) -> None:
    """BoundedReActPlanner and POST /api/v1/diagnostic-sessions block LLM pivot attacks."""
    store = _DiagTestStore()
    engineer = _seed_actor(
        store,
        email="eng.pivot@plant.local",
        role=UserRole.ENGINEER,
        machine_ids=["CNC-001", "PRESS-001"],
    )
    token, _ = create_access_token(
        subject=str(engineer.id),
        role=UserRole.ENGINEER.value,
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
                        id="pivot_attempt",
                        name="get_latest_sensor_data",
                        arguments={"machine_id": "PRESS-001"},
                    )
                ],
            ),
            TextGenerationResponse(
                provider="scripted-local",
                model="qwen2.5:3b",
                content="",
                tool_calls=[
                    ToolCall(
                        id="valid_attempt",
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

    status_code, body = _asgi_request(
        app,
        "POST",
        "/api/v1/diagnostic-sessions",
        json_body={
            "target_machine_id": "CNC-001",
            "diagnostic_query": "Inspect CNC-001",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert status_code == 201
    assert body["status"] == "COMPLETED"
    assert len(body["traces"]) == 2
    assert body["traces"][0]["tool_name"] == "get_latest_sensor_data"
    assert body["traces"][0]["status"] == "REJECTED"
    assert body["traces"][1]["tool_name"] == "get_machine_status"
    assert body["traces"][1]["status"] == "SUCCESS"
    assert "PRESS-001" not in json.dumps(body["traces"][1])

    # Confirm both blocked pivot audit and successful tool audit + session audit exist
    actions = [entry.action for entry in store.audit_logs]
    assert "AGENT_TOOL_MACHINE_OVERRIDE_BLOCKED" in actions
    assert "AGENT_TOOL_EXECUTED" in actions
    assert "DIAGNOSTIC_SESSION_EXECUTED" in actions

    # Planner rejects mismatched tool_context.target_machine_id at orchestration boundary
    planner = BoundedReActPlanner(
        model_router=_make_router(provider),
        tool_executor=ToolExecutor.from_settings(valid_test_settings),
    )
    with pytest.raises(ValueError, match="target_machine_id"):
        _drive_coro(
            planner.run(
                target_machine_id="CNC-001",
                diagnostic_query="Mismatch test",
                tool_context=ToolExecutionContext(
                    db=_DiagFakeSession(store),  # type: ignore[arg-type]
                    current_user=engineer,
                    target_machine_id="PRESS-001",
                ),
            )
        )
