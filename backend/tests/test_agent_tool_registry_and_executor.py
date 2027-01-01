"""Unit and security tests for the 9-tool read-only registry, schemas, and ToolExecutor."""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.agent import (
    APPROVED_READ_ONLY_TOOLS,
    GetMachineStatusInput,
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionStatus,
    ToolExecutor,
    ToolHandlerOutput,
    ToolNotAllowedError,
    ToolRegistry,
    create_default_tool_registry,
)
from app.core.config import Settings
from app.models.enums import FaultScenario, UserRole
from app.models.operations import MaintenanceRecord
from app.simulator import inject_fault_scenario
from tests.test_auth_api import _drive_coro
from tests.test_knowledge_base_upload import _make_fake_embed_router
from tests.test_simulator_and_telemetry_api import _seed_actor, _SimFakeSession, _SimTestStore


def test_default_registry_contains_only_nine_approved_read_only_tools(
    valid_test_settings: Settings,
) -> None:
    """Registry contains exactly the 9 roadmap read-only tools with valid metadata."""
    registry = create_default_tool_registry()
    executor = ToolExecutor.from_settings(valid_test_settings, registry=registry)

    assert set(registry.list_names()) == APPROVED_READ_ONLY_TOOLS
    assert len(registry.list_tools()) == 9
    assert all(defn.read_only is True for defn in registry.list_tools())

    ollama_tools = registry.to_ollama_tools()
    assert len(ollama_tools) == 9
    assert {t["function"]["name"] for t in ollama_tools} == APPROVED_READ_ONLY_TOOLS
    assert executor.registry is registry


def test_registry_rejects_unapproved_duplicates_and_non_readonly_tools() -> None:
    """Registry blocks unapproved names, duplicates, mutations, and dynamic lookups."""
    registry = create_default_tool_registry()

    async def _noop_handler(_db: Any, _args: Any) -> ToolHandlerOutput:
        return ToolHandlerOutput(data={})

    for forbidden_name in (
        "execute_shell",
        "run_sql",
        "control_plc_actuator",
        "inject_fault",
        "delete_asset",
        "__class__",
    ):
        with pytest.raises(ToolNotAllowedError):
            registry.register(
                ToolDefinition(
                    name=forbidden_name,
                    description="Forbidden write or system tool",
                    args_schema=GetMachineStatusInput,
                    handler=_noop_handler,
                )
            )
        assert registry.get(forbidden_name) is None
        with pytest.raises(ToolNotAllowedError):
            registry.require(forbidden_name)

    with pytest.raises(ValueError, match="Duplicate"):
        registry.register(
            ToolDefinition(
                name="get_machine_status",
                description="Duplicate",
                args_schema=GetMachineStatusInput,
                handler=_noop_handler,
            )
        )

    fresh_registry = ToolRegistry()
    with pytest.raises(ValueError, match="read_only=True"):
        fresh_registry.register(
            ToolDefinition(
                name="get_machine_status",
                description="Invalid non-readonly declaration",
                args_schema=GetMachineStatusInput,
                handler=_noop_handler,
                read_only=False,
            )
        )


def test_tool_input_validation_rejects_malformed_parameters(
    valid_test_settings: Settings,
) -> None:
    """Pydantic v2 validation rejects bad machine IDs, ranges, limits, sensors, and extras."""
    store = _SimTestStore()
    db = _SimFakeSession(store)
    admin = _seed_actor(store, email="val.admin@plant.local", role=UserRole.ADMIN, machine_ids=[])
    executor = ToolExecutor.from_settings(valid_test_settings)
    ctx = ToolExecutionContext(db=db, current_user=admin, target_machine_id="CNC-001")  # type: ignore[arg-type]

    # 1. Omitted machine_id is bound to target_machine_id; explicit empty string still fails.
    r_empty = _drive_coro(executor.execute("get_machine_status", {"machine_id": ""}, ctx))
    assert r_empty.status == ToolExecutionStatus.VALIDATION_ERROR

    # 2. Invalid machine_id patterns (injection, lowercase, path traversal, blank)
    for bad_id in ("", "cnc-001", "CNC-001; DROP TABLE", "../etc/passwd", "bad id!"):
        res = _drive_coro(executor.execute("get_machine_status", {"machine_id": bad_id}, ctx))
        assert res.status == ToolExecutionStatus.VALIDATION_ERROR

    # 3. Unexpected extra parameter rejected (`extra="forbid"`)
    r_extra = _drive_coro(
        executor.execute(
            "get_machine_status",
            {"machine_id": "CNC-001", "unexpected_override": "admin_password_123"},
            ctx,
        )
    )
    assert r_extra.status == ToolExecutionStatus.VALIDATION_ERROR
    assert r_extra.error is not None
    assert "admin_password_123" not in r_extra.error

    # 4. Invalid sensor type & excessive pagination
    r_sensor = _drive_coro(
        executor.execute(
            "get_latest_sensor_data",
            {"machine_id": "CNC-001", "sensor_type": "invalid_channel"},
            ctx,
        )
    )
    r_limit = _drive_coro(
        executor.execute("get_sensor_history", {"machine_id": "CNC-001", "limit": 999}, ctx)
    )
    assert r_sensor.status == ToolExecutionStatus.VALIDATION_ERROR
    assert r_limit.status == ToolExecutionStatus.VALIDATION_ERROR

    # 5. Inverted start_time > end_time rejected (including naive/aware UTC normalization)
    now = datetime.now(tz=UTC)
    r_dates = _drive_coro(
        executor.execute(
            "get_sensor_history",
            {
                "machine_id": "CNC-001",
                "start_time": now.isoformat(),
                "end_time": (now - timedelta(hours=1)).isoformat(),
            },
            ctx,
        )
    )
    assert r_dates.status == ToolExecutionStatus.VALIDATION_ERROR

    # 6. Blank search_knowledge_base query & oversized top_k rejected
    r_kb_blank = _drive_coro(executor.execute("search_knowledge_base", {"query": "   "}, ctx))
    r_kb_topk = _drive_coro(
        executor.execute("search_knowledge_base", {"query": "spindle bearing", "top_k": 50}, ctx)
    )
    assert r_kb_blank.status == ToolExecutionStatus.VALIDATION_ERROR
    assert r_kb_topk.status == ToolExecutionStatus.VALIDATION_ERROR


def test_all_nine_tools_execute_with_structured_outputs(
    valid_test_settings: Settings,
) -> None:
    """All 8 diagnostic tools return simulated data and search_knowledge_base returns stub."""
    store = _SimTestStore()
    db = _SimFakeSession(store)
    engineer = _seed_actor(
        store, email="eng@plant.local", role=UserRole.ENGINEER, machine_ids=["CNC-001"]
    )
    cnc = store.assets["CNC-001"]
    now = datetime.now(tz=UTC)
    store.maintenance_records.append(
        MaintenanceRecord(
            id=uuid.uuid4(),
            asset_id=cnc.id,
            maintenance_type="CALIBRATION",
            description="[SIMULATED] Quarterly spindle check",
            maintenance_date=now,
            technician="Tech A",
            status="COMPLETED",
            is_simulated=True,
            created_at=now,
        )
    )

    executor = ToolExecutor.from_settings(valid_test_settings)
    press_ctx = ToolExecutionContext(
        db=db,
        current_user=_seed_actor(
            store, email="press@plant.local", role=UserRole.ENGINEER, machine_ids=["PRESS-001"]
        ),
        target_machine_id="PRESS-001",
    )
    ctx = ToolExecutionContext(
        db=db,
        current_user=engineer,
        target_machine_id="CNC-001",
        model_router=_make_fake_embed_router(),
    )

    # Empty asset telemetry gives UNKNOWN health cleanly
    r_unknown_health = _drive_coro(
        executor.execute("get_machine_health", {"machine_id": "PRESS-001"}, press_ctx)
    )
    assert r_unknown_health.status == ToolExecutionStatus.SUCCESS
    assert r_unknown_health.data is not None
    assert r_unknown_health.data["health_state"] == "UNKNOWN"
    assert r_unknown_health.is_simulated is True
    assert r_unknown_health.data_origin == "SIMULATED"

    # Inject OVERHEATING fault on CNC-001 so readings, alerts, events, and errors exist
    inject_fault_scenario(
        db,
        cnc,
        scenario=FaultScenario.OVERHEATING,
        actor_user_id=engineer.id,
        tick_count=2,
    )

    calls: list[tuple[str, dict[str, Any]]] = [
        ("get_machine_status", {"machine_id": "CNC-001"}),
        ("get_latest_sensor_data", {"machine_id": "CNC-001"}),
        ("get_sensor_history", {"machine_id": "CNC-001", "sensor_type": "temperature", "limit": 5}),
        ("get_active_alerts", {"machine_id": "CNC-001"}),
        ("get_machine_events", {"machine_id": "CNC-001"}),
        ("get_error_logs", {"machine_id": "CNC-001"}),
        ("get_maintenance_history", {"machine_id": "CNC-001"}),
        ("get_machine_health", {"machine_id": "CNC-001"}),
    ]
    results = {}
    for tool_name, args in calls:
        res = _drive_coro(executor.execute(tool_name, args, ctx))
        assert res.status == ToolExecutionStatus.SUCCESS
        assert res.tool_name == tool_name
        assert res.error is None
        assert res.execution_time_ms >= 0.0
        assert res.is_simulated is True
        assert res.data_origin == "SIMULATED"
        assert res.data is not None
        assert res.data["machine_id"] == "CNC-001"
        results[tool_name] = res.data

    assert results["get_machine_status"]["fault_scenario"] == "OVERHEATING"
    assert len(results["get_latest_sensor_data"]["readings"]) == 5
    assert results["get_sensor_history"]["total"] == 2
    assert results["get_active_alerts"]["total"] >= 1
    assert results["get_machine_events"]["total"] == 1
    assert results["get_error_logs"]["total"] >= 1
    assert results["get_maintenance_history"]["total"] == 1
    assert results["get_machine_health"]["health_state"] == "CRITICAL"

    # Tool 9: search_knowledge_base executes live retrieval returning empty results on clean store
    r_kb = _drive_coro(
        executor.execute(
            "search_knowledge_base",
            {"query": "spindle overheating alarm code", "machine_id": "CNC-001", "top_k": 3},
            ctx,
        )
    )
    assert r_kb.status == ToolExecutionStatus.SUCCESS
    assert r_kb.error is None
    assert r_kb.is_simulated is False
    assert r_kb.data_origin == "LOCAL_KNOWLEDGE_BASE"
    assert r_kb.data is not None
    assert r_kb.data["implemented"] is True
    assert r_kb.data["machine_id"] == "CNC-001"
    assert r_kb.data["total_results"] == 0
    assert r_kb.data["results"] == []


def test_executor_safety_unknown_missing_timeout_and_sanitized_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Executor blocks unknown tools, handles missing assets, timeouts, and masks DB secrets."""
    store = _SimTestStore()
    db = _SimFakeSession(store)
    admin = _seed_actor(
        store, email="safety.admin@plant.local", role=UserRole.ADMIN, machine_ids=[]
    )
    cnc_ctx = ToolExecutionContext(db=db, current_user=admin, target_machine_id="CNC-001")
    unknown_ctx = ToolExecutionContext(db=db, current_user=admin, target_machine_id="UNKNOWN-999")
    default_executor = ToolExecutor()

    # 1. Unknown tool -> REJECTED
    r_unknown = _drive_coro(
        default_executor.execute("inject_fault", {"machine_id": "CNC-001"}, cnc_ctx)
    )
    assert r_unknown.status == ToolExecutionStatus.REJECTED
    assert r_unknown.data is None

    # 2. Missing machine -> NOT_FOUND
    r_missing = _drive_coro(
        default_executor.execute("get_machine_status", {"machine_id": "UNKNOWN-999"}, unknown_ctx)
    )
    assert r_missing.status == ToolExecutionStatus.NOT_FOUND

    # 3. Simulated Timeout & DB secret masking via custom registry
    async def _timeout_handler(_db: Any, _args: Any) -> ToolHandlerOutput:
        raise TimeoutError("internal wait failed")

    async def _db_fail_handler(_db: Any, _args: Any) -> ToolHandlerOutput:
        raise RuntimeError("postgresql+psycopg://app:TopSecretDbPassword99@127.0.0.1:5432/db")

    custom_reg = ToolRegistry()
    custom_reg.register(
        ToolDefinition(
            name="get_machine_status",
            description="timeout test",
            args_schema=GetMachineStatusInput,
            handler=_timeout_handler,
        )
    )
    custom_reg.register(
        ToolDefinition(
            name="get_machine_health",
            description="error test",
            args_schema=GetMachineStatusInput,
            handler=_db_fail_handler,
        )
    )
    custom_exec = ToolExecutor(registry=custom_reg, default_timeout_seconds=1.0)

    r_timeout = _drive_coro(
        custom_exec.execute("get_machine_status", {"machine_id": "CNC-001"}, cnc_ctx)
    )
    assert r_timeout.status == ToolExecutionStatus.TIMEOUT
    assert r_timeout.data is None

    with caplog.at_level(logging.ERROR):
        r_err = _drive_coro(
            custom_exec.execute("get_machine_health", {"machine_id": "CNC-001"}, cnc_ctx)
        )
    assert r_err.status == ToolExecutionStatus.ERROR
    assert r_err.data is None
    assert r_err.error is not None
    assert "TopSecretDbPassword99" not in r_err.error
    assert "TopSecretDbPassword99" not in caplog.text
