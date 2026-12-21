"""Transactional persistence and query service for simulated industrial telemetry."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.asset import Asset
from app.models.enums import AlertStatus, FaultScenario, SensorType
from app.models.operations import Alert, ErrorLog, MachineEvent, MaintenanceRecord
from app.models.telemetry import TelemetryReading
from app.services.audit_service import record_audit_event
from app.simulator.generator import (
    DATA_ORIGIN_SIMULATED,
    generate_simulated_tick,
)
from app.simulator.profiles import FAULT_PROFILES

_TICK_INTERVAL_SECONDS = 5


@dataclass(frozen=True)
class SimulationRunResult:
    """Result summary produced after persisting simulated ticks."""

    asset_id: str
    fault_scenario: FaultScenario
    ticks_generated: int
    readings_created: list[TelemetryReading]
    alerts_triggered: list[Alert]
    error_logs_created: list[ErrorLog]
    alerts_resolved: int
    event: MachineEvent | None


def get_current_fault_scenario(db: Session, asset: Asset) -> FaultScenario:
    """Return the most recent simulated fault scenario active for an asset."""
    latest_scenario = db.scalar(
        select(TelemetryReading.fault_scenario)
        .where(TelemetryReading.asset_id == asset.id)
        .order_by(TelemetryReading.recorded_at.desc(), TelemetryReading.id.desc())
        .limit(1)
    )
    if latest_scenario is None:
        return FaultScenario.NORMAL
    try:
        return FaultScenario(latest_scenario)
    except ValueError:
        return FaultScenario.NORMAL


def _next_tick_index(db: Session, asset: Asset) -> int:
    total_sensor_rows = int(
        db.scalar(
            select(func.count())
            .select_from(TelemetryReading)
            .where(TelemetryReading.asset_id == asset.id)
        )
        or 0
    )
    sensor_count = len(SensorType)
    return total_sensor_rows // sensor_count


def _persist_ticks_core(
    db: Session,
    asset: Asset,
    *,
    scenario: FaultScenario,
    tick_count: int,
    start_tick_index: int | None = None,
    base_timestamp: datetime | None = None,
) -> tuple[list[TelemetryReading], list[Alert], list[ErrorLog]]:
    """Generate deterministic telemetry ticks and persist triggered alerts/errors."""
    tick_start = start_tick_index if start_tick_index is not None else _next_tick_index(db, asset)
    now = base_timestamp or datetime.now(tz=UTC)

    active_alert_types = set(
        db.scalars(
            select(Alert.alert_type).where(
                Alert.asset_id == asset.id,
                Alert.status == AlertStatus.ACTIVE.value,
            )
        )
    )

    created_readings: list[TelemetryReading] = []
    triggered_alerts: list[Alert] = []
    created_errors: list[ErrorLog] = []

    for offset in range(tick_count):
        tick_idx = tick_start + offset
        tick_ts = now - timedelta(seconds=_TICK_INTERVAL_SECONDS * (tick_count - 1 - offset))
        points = generate_simulated_tick(
            asset.asset_id,
            fault_scenario=scenario,
            tick_index=tick_idx,
            recorded_at=tick_ts,
        )
        for point in points:
            reading = TelemetryReading(
                asset_id=asset.id,
                sensor_type=point.sensor_type.value,
                value=point.value,
                unit=point.unit,
                fault_scenario=scenario.value,
                is_simulated=True,
                recorded_at=point.recorded_at,
                metadata_json={
                    "data_origin": DATA_ORIGIN_SIMULATED,
                    "tick_index": point.tick_index,
                    "threshold_breached": point.threshold.breached,
                    "severity": point.threshold.severity.value,
                },
            )
            db.add(reading)
            created_readings.append(reading)

            if point.threshold.breached and point.threshold.alert_type is not None:
                alert_type = point.threshold.alert_type
                if alert_type not in active_alert_types:
                    active_alert_types.add(alert_type)
                    alert = Alert(
                        asset_id=asset.id,
                        alert_type=alert_type,
                        severity=point.threshold.severity.value,
                        description=point.threshold.description or f"[SIMULATED] {alert_type}",
                        status=AlertStatus.ACTIVE.value,
                        is_simulated=True,
                        created_at=point.recorded_at,
                    )
                    db.add(alert)
                    triggered_alerts.append(alert)

                    error_log = ErrorLog(
                        error_code=point.threshold.error_code or "SIM_ERR_THRESHOLD",
                        asset_id=asset.id,
                        error_category="SIMULATED_TELEMETRY",
                        error_message=point.threshold.description or f"[SIMULATED] {alert_type}",
                        severity=point.threshold.severity.value,
                        is_simulated=True,
                        occurred_at=point.recorded_at,
                        metadata_json={
                            "data_origin": DATA_ORIGIN_SIMULATED,
                            "fault_scenario": scenario.value,
                            "sensor_type": point.sensor_type.value,
                            "value": point.value,
                            "unit": point.unit,
                        },
                    )
                    db.add(error_log)
                    created_errors.append(error_log)

    return created_readings, triggered_alerts, created_errors


def _resolve_active_simulated_alerts(db: Session, asset: Asset, resolved_at: datetime) -> int:
    active_alerts = list(
        db.scalars(
            select(Alert).where(
                Alert.asset_id == asset.id,
                Alert.is_simulated.is_(True),
                Alert.status == AlertStatus.ACTIVE.value,
            )
        )
    )
    for alert in active_alerts:
        alert.status = AlertStatus.RESOLVED.value
        alert.resolved_at = resolved_at
    return len(active_alerts)


def simulate_asset_ticks(
    db: Session,
    asset: Asset,
    *,
    actor_user_id: uuid.UUID,
    tick_count: int = 1,
    fault_scenario: FaultScenario | None = None,
) -> SimulationRunResult:
    """Persist deterministic telemetry ticks for an asset and audit the simulator run."""
    target_scenario = (
        fault_scenario if fault_scenario is not None else get_current_fault_scenario(db, asset)
    )
    now = datetime.now(tz=UTC)
    resolved_count = 0
    if target_scenario == FaultScenario.NORMAL:
        resolved_count = _resolve_active_simulated_alerts(db, asset, now)

    readings, alerts, errors = _persist_ticks_core(
        db,
        asset,
        scenario=target_scenario,
        tick_count=tick_count,
        base_timestamp=now,
    )
    record_audit_event(
        db,
        action="SIMULATOR_TICKS_GENERATED",
        resource_type="asset",
        resource_id=asset.asset_id,
        user_id=actor_user_id,
        outcome="SUCCESS",
        metadata={
            "fault_scenario": target_scenario.value,
            "tick_count": tick_count,
            "readings_created": len(readings),
            "alerts_triggered": len(alerts),
            "data_origin": DATA_ORIGIN_SIMULATED,
        },
        commit=False,
    )
    db.commit()
    for reading in readings:
        db.refresh(reading)
    return SimulationRunResult(
        asset_id=asset.asset_id,
        fault_scenario=target_scenario,
        ticks_generated=tick_count,
        readings_created=readings,
        alerts_triggered=alerts,
        error_logs_created=errors,
        alerts_resolved=resolved_count,
        event=None,
    )


def inject_fault_scenario(
    db: Session,
    asset: Asset,
    *,
    scenario: FaultScenario,
    actor_user_id: uuid.UUID,
    tick_count: int = 1,
) -> SimulationRunResult:
    """Inject (or reset via NORMAL) a deterministic simulated fault scenario."""
    previous_scenario = get_current_fault_scenario(db, asset)
    now = datetime.now(tz=UTC)
    resolved_count = 0

    if scenario == FaultScenario.NORMAL:
        resolved_count = _resolve_active_simulated_alerts(db, asset, now)
        event_type = "FAULT_RESET"
        audit_action = "SIMULATOR_FAULT_RESET"
        event_desc = (
            f"[SIMULATED] Fault profile reset to NORMAL (previous={previous_scenario.value})."
        )
    else:
        event_type = "FAULT_INJECTED"
        audit_action = "SIMULATOR_FAULT_INJECTED"
        fault_summary = FAULT_PROFILES[scenario].description
        event_desc = f"[SIMULATED] Fault scenario {scenario.value} injected: {fault_summary}"

    event = MachineEvent(
        asset_id=asset.id,
        event_type=event_type,
        description=event_desc,
        is_simulated=True,
        event_timestamp=now,
        metadata_json={
            "data_origin": DATA_ORIGIN_SIMULATED,
            "previous_scenario": previous_scenario.value,
            "fault_scenario": scenario.value,
            "tick_count": tick_count,
        },
    )
    db.add(event)

    readings, alerts, errors = _persist_ticks_core(
        db,
        asset,
        scenario=scenario,
        tick_count=tick_count,
        base_timestamp=now,
    )
    record_audit_event(
        db,
        action=audit_action,
        resource_type="asset",
        resource_id=asset.asset_id,
        user_id=actor_user_id,
        outcome="SUCCESS",
        metadata={
            "previous_scenario": previous_scenario.value,
            "fault_scenario": scenario.value,
            "tick_count": tick_count,
            "alerts_triggered": len(alerts),
            "alerts_resolved": resolved_count,
            "data_origin": DATA_ORIGIN_SIMULATED,
        },
        commit=False,
    )
    db.commit()
    db.refresh(event)
    for reading in readings:
        db.refresh(reading)
    return SimulationRunResult(
        asset_id=asset.asset_id,
        fault_scenario=scenario,
        ticks_generated=tick_count,
        readings_created=readings,
        alerts_triggered=alerts,
        error_logs_created=errors,
        alerts_resolved=resolved_count,
        event=event,
    )


def get_latest_telemetry(db: Session, asset: Asset) -> list[TelemetryReading]:
    """Return the newest reading for each of the five monitored sensor channels."""
    latest: list[TelemetryReading] = []
    for sensor_type in SensorType:
        row = db.scalar(
            select(TelemetryReading)
            .where(
                TelemetryReading.asset_id == asset.id,
                TelemetryReading.sensor_type == sensor_type.value,
            )
            .order_by(TelemetryReading.recorded_at.desc(), TelemetryReading.id.desc())
            .limit(1)
        )
        if row is not None:
            latest.append(row)
    return latest


def query_telemetry_history(
    db: Session,
    asset: Asset,
    *,
    sensor_type: SensorType | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[TelemetryReading], int]:
    """Return paginated historical telemetry readings ordered newest-first."""
    filters = [TelemetryReading.asset_id == asset.id]
    if sensor_type is not None:
        filters.append(TelemetryReading.sensor_type == sensor_type.value)
    if start_time is not None:
        filters.append(TelemetryReading.recorded_at >= start_time)
    if end_time is not None:
        filters.append(TelemetryReading.recorded_at <= end_time)

    count_stmt = select(func.count()).select_from(TelemetryReading).where(*filters)
    items_stmt = (
        select(TelemetryReading)
        .where(*filters)
        .order_by(TelemetryReading.recorded_at.desc(), TelemetryReading.id.desc())
        .limit(limit)
        .offset(offset)
    )
    total = int(db.scalar(count_stmt) or 0)
    items = list(db.scalars(items_stmt))
    return items, total


def query_alerts(
    db: Session,
    asset: Asset,
    *,
    status_filter: str | None = None,
    severity: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Alert], int]:
    """Return paginated alerts for an asset ordered newest-first."""
    filters = [Alert.asset_id == asset.id]
    if status_filter:
        filters.append(Alert.status == status_filter.strip().upper())
    if severity:
        filters.append(Alert.severity == severity.strip().upper())

    count_stmt = select(func.count()).select_from(Alert).where(*filters)
    items_stmt = (
        select(Alert)
        .where(*filters)
        .order_by(Alert.created_at.desc(), Alert.id.desc())
        .limit(limit)
        .offset(offset)
    )
    total = int(db.scalar(count_stmt) or 0)
    items = list(db.scalars(items_stmt))
    return items, total


def query_machine_events(
    db: Session,
    asset: Asset,
    *,
    event_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[MachineEvent], int]:
    """Return paginated machine operational events ordered newest-first."""
    filters = [MachineEvent.asset_id == asset.id]
    if event_type:
        filters.append(MachineEvent.event_type == event_type.strip())

    count_stmt = select(func.count()).select_from(MachineEvent).where(*filters)
    items_stmt = (
        select(MachineEvent)
        .where(*filters)
        .order_by(MachineEvent.event_timestamp.desc(), MachineEvent.id.desc())
        .limit(limit)
        .offset(offset)
    )
    total = int(db.scalar(count_stmt) or 0)
    items = list(db.scalars(items_stmt))
    return items, total


def query_error_logs(
    db: Session,
    asset: Asset,
    *,
    severity: str | None = None,
    error_category: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[ErrorLog], int]:
    """Return paginated equipment error logs for an asset ordered newest-first."""
    filters = [ErrorLog.asset_id == asset.id]
    if severity:
        filters.append(ErrorLog.severity == severity.strip().upper())
    if error_category:
        filters.append(ErrorLog.error_category == error_category.strip())

    count_stmt = select(func.count()).select_from(ErrorLog).where(*filters)
    items_stmt = (
        select(ErrorLog)
        .where(*filters)
        .order_by(ErrorLog.occurred_at.desc(), ErrorLog.id.desc())
        .limit(limit)
        .offset(offset)
    )
    total = int(db.scalar(count_stmt) or 0)
    items = list(db.scalars(items_stmt))
    return items, total


def query_maintenance_records(
    db: Session,
    asset: Asset,
    *,
    status_filter: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[MaintenanceRecord], int]:
    """Return paginated maintenance records for an asset ordered newest-first."""
    filters = [MaintenanceRecord.asset_id == asset.id]
    if status_filter:
        filters.append(MaintenanceRecord.status == status_filter.strip().upper())

    count_stmt = select(func.count()).select_from(MaintenanceRecord).where(*filters)
    items_stmt = (
        select(MaintenanceRecord)
        .where(*filters)
        .order_by(MaintenanceRecord.maintenance_date.desc(), MaintenanceRecord.id.desc())
        .limit(limit)
        .offset(offset)
    )
    total = int(db.scalar(count_stmt) or 0)
    items = list(db.scalars(items_stmt))
    return items, total


def get_asset_simulator_status(db: Session, asset: Asset) -> dict[str, object]:
    """Assemble simulator status summary for an industrial asset."""
    current_scenario = get_current_fault_scenario(db, asset)
    active_alert_count = int(
        db.scalar(
            select(func.count())
            .select_from(Alert)
            .where(Alert.asset_id == asset.id, Alert.status == AlertStatus.ACTIVE.value)
        )
        or 0
    )
    total_readings = int(
        db.scalar(
            select(func.count())
            .select_from(TelemetryReading)
            .where(TelemetryReading.asset_id == asset.id)
        )
        or 0
    )
    latest_recorded_at = db.scalar(
        select(TelemetryReading.recorded_at)
        .where(TelemetryReading.asset_id == asset.id)
        .order_by(TelemetryReading.recorded_at.desc(), TelemetryReading.id.desc())
        .limit(1)
    )
    return {
        "asset_id": asset.asset_id,
        "fault_scenario": current_scenario.value,
        "active_alert_count": active_alert_count,
        "total_readings": total_readings,
        "latest_recorded_at": latest_recorded_at,
        "is_simulated": asset.is_simulated,
        "data_origin": DATA_ORIGIN_SIMULATED,
    }
