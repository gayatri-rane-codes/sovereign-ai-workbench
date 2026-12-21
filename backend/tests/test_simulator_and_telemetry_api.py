"""Unit and isolated ASGI tests for deterministic telemetry simulator, APIs, and safe errors."""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request

from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.db.seed import INITIAL_ASSET_IDS
from app.db.session import get_db_dep
from app.main import create_app
from app.models.asset import Asset
from app.models.enums import AlertStatus, FaultScenario, SensorType, UserRole
from app.models.operations import Alert, AuditLog, ErrorLog, MachineEvent, MaintenanceRecord
from app.models.telemetry import TelemetryReading
from app.models.user import User, UserMachineScope
from app.simulator import DATA_ORIGIN_SIMULATED, generate_simulated_tick
from tests.test_auth_api import _asgi_request, _drive_coro


class _SimTestStore:
    def __init__(self) -> None:
        now = datetime.now(tz=UTC)
        self.users: dict[uuid.UUID, User] = {}
        self.assets: dict[str, Asset] = {
            code: Asset(
                id=uuid.uuid4(),
                asset_id=code,
                is_simulated=True,
                created_at=now,
                updated_at=now,
            )
            for code in INITIAL_ASSET_IDS
        }
        self.scopes: list[UserMachineScope] = []
        self.readings: list[TelemetryReading] = []
        self.alerts: list[Alert] = []
        self.events: list[MachineEvent] = []
        self.error_logs: list[ErrorLog] = []
        self.maintenance_records: list[MaintenanceRecord] = []
        self.audit_logs: list[AuditLog] = []
        self._reading_seq = 1


class _SimFakeSession:
    def __init__(self, store: _SimTestStore) -> None:
        self.store = store
        self._pending: list[Any] = []

    def add(self, obj: Any) -> None:
        now = datetime.now(tz=UTC)
        if isinstance(obj, TelemetryReading):
            if getattr(obj, "id", None) is None:
                obj.id = self.store._reading_seq
                self.store._reading_seq += 1
        elif getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        if hasattr(obj, "recorded_at") and getattr(obj, "recorded_at", None) is None:
            obj.recorded_at = now
        if hasattr(obj, "event_timestamp") and getattr(obj, "event_timestamp", None) is None:
            obj.event_timestamp = now
        if hasattr(obj, "occurred_at") and getattr(obj, "occurred_at", None) is None:
            obj.occurred_at = now
        self._pending.append(obj)

    def refresh(self, _obj: Any) -> None:
        pass

    def flush(self) -> None:
        for obj in self._pending:
            if isinstance(obj, User):
                self.store.users[obj.id] = obj
            elif isinstance(obj, UserMachineScope):
                obj.asset = next(
                    (a for a in self.store.assets.values() if a.id == obj.asset_id), None
                )
                if obj not in self.store.scopes:
                    self.store.scopes.append(obj)
            elif isinstance(obj, TelemetryReading):
                if obj not in self.store.readings:
                    self.store.readings.append(obj)
            elif isinstance(obj, Alert):
                if obj not in self.store.alerts:
                    self.store.alerts.append(obj)
            elif isinstance(obj, MachineEvent):
                if obj not in self.store.events:
                    self.store.events.append(obj)
            elif isinstance(obj, ErrorLog):
                if obj not in self.store.error_logs:
                    self.store.error_logs.append(obj)
            elif isinstance(obj, MaintenanceRecord):
                if obj not in self.store.maintenance_records:
                    self.store.maintenance_records.append(obj)
            elif isinstance(obj, AuditLog):
                if obj not in self.store.audit_logs:
                    self.store.audit_logs.append(obj)
        self._pending.clear()
        for user in self.store.users.values():
            user.machine_scopes = [s for s in self.store.scopes if s.user_id == user.id]

    def commit(self) -> None:
        self.flush()

    def rollback(self) -> None:
        self._pending.clear()

    def _sync_user(self, user: User) -> User:
        user.machine_scopes = [s for s in self.store.scopes if s.user_id == user.id]
        return user

    def scalar(self, stmt: Any) -> Any:
        compiled = stmt.compile()
        sql = str(compiled)
        params = compiled.params

        if "FROM users" in sql and "WHERE users.id =" in sql:
            raw_id = next(iter(params.values()))
            uid = raw_id if isinstance(raw_id, uuid.UUID) else uuid.UUID(str(raw_id))
            user = self.store.users.get(uid)
            return self._sync_user(user) if user is not None else None

        if "FROM assets" in sql and "WHERE assets.asset_id =" in sql:
            code = next(iter(params.values()))
            return self.store.assets.get(code)

        if "FROM telemetry_readings" in sql:
            asset_uuid = params.get("asset_id_1")
            matches = [r for r in self.store.readings if r.asset_id == asset_uuid]
            if "count(*)" in sql.lower():
                if "sensor_type" in sql:
                    st_val = params.get("sensor_type_1")
                    matches = [r for r in matches if r.sensor_type == st_val]
                return len(matches)
            if "sensor_type =" in sql:
                st_val = params.get("sensor_type_1")
                matches = [r for r in matches if r.sensor_type == st_val]
            if not matches:
                return None
            newest = max(matches, key=lambda r: (r.recorded_at, r.id))
            if "SELECT telemetry_readings.fault_scenario" in sql:
                return newest.fault_scenario
            if "SELECT telemetry_readings.recorded_at" in sql:
                return newest.recorded_at
            return newest

        if "count(*)" in sql.lower() and "FROM alerts" in sql:
            return len(self._filter_alerts(params))
        if "count(*)" in sql.lower() and "FROM machine_events" in sql:
            return len(self._filter_events(params))
        if "count(*)" in sql.lower() and "FROM error_logs" in sql:
            return len(self._filter_errors(params))
        if "count(*)" in sql.lower() and "FROM maintenance_records" in sql:
            return len(self._filter_maintenance(params))

        return None

    def _filter_alerts(self, params: dict[str, Any]) -> list[Alert]:
        items = list(self.store.alerts)
        if "asset_id_1" in params:
            items = [a for a in items if a.asset_id == params["asset_id_1"]]
        for k, v in params.items():
            if k.startswith("status"):
                items = [a for a in items if a.status == v]
            elif k.startswith("severity"):
                items = [a for a in items if a.severity == v]
        items.sort(key=lambda a: (a.created_at, str(a.id)), reverse=True)
        return items

    def _filter_events(self, params: dict[str, Any]) -> list[MachineEvent]:
        items = list(self.store.events)
        if "asset_id_1" in params:
            items = [e for e in items if e.asset_id == params["asset_id_1"]]
        for k, v in params.items():
            if k.startswith("event_type"):
                items = [e for e in items if e.event_type == v]
        items.sort(key=lambda e: (e.event_timestamp, str(e.id)), reverse=True)
        return items

    def _filter_errors(self, params: dict[str, Any]) -> list[ErrorLog]:
        items = list(self.store.error_logs)
        if "asset_id_1" in params:
            items = [e for e in items if e.asset_id == params["asset_id_1"]]
        for k, v in params.items():
            if k.startswith("severity"):
                items = [e for e in items if e.severity == v]
            elif k.startswith("error_category"):
                items = [e for e in items if e.error_category == v]
        items.sort(key=lambda e: (e.occurred_at, str(e.id)), reverse=True)
        return items

    def _filter_maintenance(self, params: dict[str, Any]) -> list[MaintenanceRecord]:
        items = list(self.store.maintenance_records)
        if "asset_id_1" in params:
            items = [m for m in items if m.asset_id == params["asset_id_1"]]
        for k, v in params.items():
            if k.startswith("status"):
                items = [m for m in items if m.status == v]
        items.sort(key=lambda m: (m.maintenance_date, str(m.id)), reverse=True)
        return items

    def scalars(self, stmt: Any) -> list[Any]:
        compiled = stmt.compile()
        sql = str(compiled)
        params = compiled.params

        if "SELECT alerts.alert_type" in sql:
            return [a.alert_type for a in self._filter_alerts(params)]
        if "FROM alerts" in sql:
            return self._filter_alerts(params)
        if "FROM telemetry_readings" in sql:
            asset_uuid = params.get("asset_id_1")
            items = [r for r in self.store.readings if r.asset_id == asset_uuid]
            for k, v in params.items():
                if k.startswith("sensor_type"):
                    items = [r for r in items if r.sensor_type == v]
            items.sort(key=lambda r: (r.recorded_at, r.id), reverse=True)
            return items
        if "FROM machine_events" in sql:
            return self._filter_events(params)
        if "FROM error_logs" in sql:
            return self._filter_errors(params)
        if "FROM maintenance_records" in sql:
            return self._filter_maintenance(params)
        return []

    def close(self) -> None:
        pass


def _build_sim_app(settings: Settings) -> tuple[Any, _SimTestStore]:
    store = _SimTestStore()
    app = create_app(settings_override=settings)

    async def _override_db(request: Request) -> _SimFakeSession:
        existing: _SimFakeSession | None = getattr(request.state, "_db_session", None)
        if existing is not None:
            return existing
        session = _SimFakeSession(store)
        request.state._db_session = session
        return session

    app.dependency_overrides[get_db_dep] = _override_db
    return app, store


def _seed_actor(
    store: _SimTestStore,
    *,
    email: str,
    role: UserRole,
    machine_ids: list[str],
) -> User:
    now = datetime.now(tz=UTC)
    user = User(
        id=uuid.uuid4(),
        name=role.value.title(),
        email=email,
        department="Operations",
        role=role.value,
        hashed_password=hash_password("ValidTestPass123"),
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    store.users[user.id] = user
    for code in machine_ids:
        asset = store.assets[code]
        scope = UserMachineScope(
            id=uuid.uuid4(), user_id=user.id, asset_id=asset.id, created_at=now
        )
        scope.asset = asset
        store.scopes.append(scope)
    user.machine_scopes = [s for s in store.scopes if s.user_id == user.id]
    return user


def test_deterministic_generator_covers_all_assets_sensors_and_faults() -> None:
    """All 5 assets, 5 sensors, and 6 fault scenarios produce deterministic labeled telemetry."""
    fixed_ts = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)

    for asset_code in INITIAL_ASSET_IDS:
        for scenario in FaultScenario:
            run_a = generate_simulated_tick(
                asset_code, fault_scenario=scenario, tick_index=7, recorded_at=fixed_ts
            )
            run_b = generate_simulated_tick(
                asset_code, fault_scenario=scenario, tick_index=7, recorded_at=fixed_ts
            )
            assert run_a == run_b
            assert [p.sensor_type for p in run_a] == list(SensorType)
            assert all(p.is_simulated is True for p in run_a)
            assert all(p.data_origin == DATA_ORIGIN_SIMULATED for p in run_a)

            breached_sensors = {p.sensor_type for p in run_a if p.threshold.breached}
            if scenario == FaultScenario.NORMAL:
                assert breached_sensors == set()
            elif scenario == FaultScenario.OVERHEATING:
                assert SensorType.TEMPERATURE in breached_sensors
            elif scenario == FaultScenario.HIGH_VIBRATION:
                assert SensorType.VIBRATION in breached_sensors
            elif scenario == FaultScenario.LOW_PRESSURE:
                assert SensorType.PRESSURE in breached_sensors
            elif scenario == FaultScenario.MOTOR_OVERCURRENT:
                assert SensorType.MOTOR_CURRENT in breached_sensors
            elif scenario == FaultScenario.COMBINED_OVERHEATING_VIBRATION:
                assert SensorType.TEMPERATURE in breached_sensors
                assert SensorType.VIBRATION in breached_sensors


def test_telemetry_apis_fault_injection_isolation_and_audit(
    valid_test_settings: Settings,
) -> None:
    """Telemetry reads and fault injection enforce RBAC, machine scope, and simulation labels."""
    app, store = _build_sim_app(valid_test_settings)
    viewer = _seed_actor(
        store, email="viewer@plant.local", role=UserRole.VIEWER, machine_ids=["CNC-001"]
    )
    engineer = _seed_actor(
        store, email="engineer@plant.local", role=UserRole.ENGINEER, machine_ids=["CNC-001"]
    )
    admin = _seed_actor(store, email="admin@plant.local", role=UserRole.ADMIN, machine_ids=[])

    cnc_asset = store.assets["CNC-001"]
    maint_now = datetime.now(tz=UTC)
    store.maintenance_records.append(
        MaintenanceRecord(
            id=uuid.uuid4(),
            asset_id=cnc_asset.id,
            maintenance_type="PREVENTIVE_INSPECTION",
            description="[SIMULATED] Spindle bearing lubrication check",
            maintenance_date=maint_now,
            technician="Tech A",
            status="COMPLETED",
            is_simulated=True,
            created_at=maint_now,
        )
    )

    viewer_tok, _ = create_access_token(
        subject=str(viewer.id), role=viewer.role, settings=valid_test_settings
    )
    eng_tok, _ = create_access_token(
        subject=str(engineer.id), role=engineer.role, settings=valid_test_settings
    )
    admin_tok, _ = create_access_token(
        subject=str(admin.id), role=admin.role, settings=valid_test_settings
    )

    # 1. VIEWER cannot inject faults (403) -> logged in AuditLog
    s_viewer_fault, _ = _asgi_request(
        app,
        "POST",
        "/api/v1/assets/CNC-001/faults",
        json_body={"fault_scenario": "OVERHEATING", "tick_count": 2},
        headers={"Authorization": f"Bearer {viewer_tok}"},
    )
    assert s_viewer_fault == 403

    # 2. ENGINEER cannot access unassigned PRESS-001 for read or fault injection (403)
    s_eng_cross_read, _ = _asgi_request(
        app,
        "GET",
        "/api/v1/assets/PRESS-001/telemetry/latest",
        headers={"Authorization": f"Bearer {eng_tok}"},
    )
    s_eng_cross_fault, _ = _asgi_request(
        app,
        "POST",
        "/api/v1/assets/PRESS-001/faults",
        json_body={"fault_scenario": "LOW_PRESSURE", "tick_count": 1},
        headers={"Authorization": f"Bearer {eng_tok}"},
    )
    assert s_eng_cross_read == 403
    assert s_eng_cross_fault == 403

    # 3. ENGINEER injects COMBINED_OVERHEATING_VIBRATION on authorized CNC-001
    s_inject, inject_body = _asgi_request(
        app,
        "POST",
        "/api/v1/assets/CNC-001/faults",
        json_body={"fault_scenario": "COMBINED_OVERHEATING_VIBRATION", "tick_count": 2},
        headers={"Authorization": f"Bearer {eng_tok}"},
    )
    assert s_inject == 200
    assert inject_body["asset_id"] == "CNC-001"
    assert inject_body["fault_scenario"] == "COMBINED_OVERHEATING_VIBRATION"
    assert inject_body["ticks_generated"] == 2
    assert inject_body["readings_created"] == 10
    assert inject_body["alerts_triggered"] >= 2
    assert inject_body["is_simulated"] is True
    assert inject_body["data_origin"] == "SIMULATED"

    # 4. VIEWER reads latest, history, alerts, events, error-logs, maintenance, status
    for path in (
        "/api/v1/assets/CNC-001/status",
        "/api/v1/assets/CNC-001/telemetry/latest",
        "/api/v1/assets/CNC-001/telemetry/history",
        "/api/v1/assets/CNC-001/alerts",
        "/api/v1/assets/CNC-001/events",
        "/api/v1/assets/CNC-001/error-logs",
        "/api/v1/assets/CNC-001/maintenance",
    ):
        code, body = _asgi_request(
            app,
            "GET",
            path,
            headers={"Authorization": f"Bearer {viewer_tok}"},
        )
        assert code == 200, f"Expected 200 for {path}, got {code}"
        assert body["is_simulated"] is True
        assert body["data_origin"] == "SIMULATED"

    # 5. Reset fault to NORMAL via ENGINEER and verify alerts resolved
    s_reset, reset_body = _asgi_request(
        app,
        "POST",
        "/api/v1/assets/CNC-001/faults/reset",
        headers={"Authorization": f"Bearer {eng_tok}"},
    )
    assert s_reset == 200
    assert reset_body["fault_scenario"] == "NORMAL"
    assert reset_body["alerts_resolved"] >= 2
    assert all(a.status == AlertStatus.RESOLVED.value for a in store.alerts)

    # 6. ADMIN injects fault on PRESS-001 and simulates additional ticks
    s_admin_fault, admin_body = _asgi_request(
        app,
        "POST",
        "/api/v1/assets/PRESS-001/faults",
        json_body={"fault_scenario": "LOW_PRESSURE", "tick_count": 1},
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert s_admin_fault == 200
    assert admin_body["asset_id"] == "PRESS-001"
    assert any(a.action == "SIMULATOR_FAULT_INJECTED" for a in store.audit_logs)


def test_request_id_correlation_and_safe_error_responses(
    valid_test_settings: Settings,
) -> None:
    """Validation and unhandled 500 errors correlate request IDs without leaking secrets."""
    app, _store = _build_sim_app(valid_test_settings)

    boom_router = APIRouter()

    @boom_router.get("/api/v1/_test-boom")
    async def _boom() -> dict[str, str]:
        raise RuntimeError("postgresql+psycopg://app:TopSecretDbPass@127.0.0.1:5432/db")

    app.include_router(boom_router)

    # 1. Valid X-Request-ID is echoed cleanly on normal responses
    messages: list[dict[str, Any]] = []
    req_headers = [(b"x-request-id", b"req-trace-abc-123")]
    sent = False

    async def _receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(msg: dict[str, Any]) -> None:
        messages.append(msg)

    _drive_coro(
        app(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "path": "/health",
                "raw_path": b"/health",
                "query_string": b"",
                "headers": req_headers,
                "scheme": "http",
                "server": ("testserver", 80),
            },
            _receive,
            _send,
        )
    )
    start_msg = next(m for m in messages if m["type"] == "http.response.start")
    resp_headers = {k.lower(): v.decode("ascii") for k, v in start_msg["headers"]}
    assert resp_headers[b"x-request-id"] == "req-trace-abc-123"

    # 2. Validation error (422) never reflects raw submitted password/secret input
    status_422, body_422 = _asgi_request(
        app,
        "POST",
        "/api/v1/auth/register",
        json_body={
            "name": "A",
            "email": "not-an-email",
            "department": "Ops",
            "password": "SensitiveSubmittedPassword999!",
        },
    )
    assert status_422 == 422
    assert "request_id" in body_422
    assert "SensitiveSubmittedPassword999!" not in json.dumps(body_422)

    # 3. Unhandled 500 masks internal exception message and DB credentials
    status_500, body_500 = _asgi_request(
        app,
        "GET",
        "/api/v1/_test-boom",
        headers={"X-Request-ID": "trace-500-safe"},
    )
    assert status_500 == 500
    assert body_500 == {
        "detail": "An internal server error occurred.",
        "request_id": "trace-500-safe",
    }
    assert "TopSecretDbPass" not in json.dumps(body_500)
