"""RBAC- and machine-scope-protected simulated telemetry, alerts, events, and fault APIs."""

from datetime import datetime

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.rbac import Capability, enforce_machine_access, require_capability
from app.db.session import get_db_dep
from app.models.asset import Asset
from app.models.enums import FaultScenario, SensorType
from app.models.operations import Alert, ErrorLog, MachineEvent, MaintenanceRecord
from app.models.telemetry import TelemetryReading
from app.models.user import User
from app.schemas.telemetry import (
    AlertListResponse,
    AlertResponse,
    AssetSimulatorStatusResponse,
    ErrorLogListResponse,
    ErrorLogResponse,
    FaultInjectRequest,
    LatestTelemetryResponse,
    MachineEventListResponse,
    MachineEventResponse,
    MaintenanceRecordListResponse,
    MaintenanceRecordResponse,
    SimulateTicksRequest,
    SimulationExecutionResponse,
    TelemetryHistoryResponse,
    TelemetryReadingResponse,
)
from app.simulator import (
    DATA_ORIGIN_SIMULATED,
    SimulationRunResult,
    get_asset_simulator_status,
    get_current_fault_scenario,
    get_latest_telemetry,
    inject_fault_scenario,
    query_alerts,
    query_error_logs,
    query_machine_events,
    query_maintenance_records,
    query_telemetry_history,
    simulate_asset_ticks,
)

router = APIRouter(prefix="/api/v1/assets/{asset_id}", tags=["telemetry"])

_require_telemetry_viewer = require_capability(Capability.VIEW_ASSETS_TELEMETRY)
_require_fault_injector = require_capability(Capability.INJECT_SIMULATED_FAULTS)


def _reading_to_response(reading: TelemetryReading, asset_code: str) -> TelemetryReadingResponse:
    return TelemetryReadingResponse(
        id=reading.id,
        asset_id=asset_code,
        sensor_type=reading.sensor_type,
        value=reading.value,
        unit=reading.unit,
        fault_scenario=reading.fault_scenario,
        is_simulated=reading.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
        recorded_at=reading.recorded_at,
        metadata_json=reading.metadata_json,
    )


def _alert_to_response(alert: Alert, asset_code: str) -> AlertResponse:
    return AlertResponse(
        id=alert.id,
        asset_id=asset_code,
        alert_type=alert.alert_type,
        severity=alert.severity,
        description=alert.description,
        status=alert.status,
        is_simulated=alert.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
        created_at=alert.created_at,
        resolved_at=alert.resolved_at,
    )


def _event_to_response(event: MachineEvent, asset_code: str) -> MachineEventResponse:
    return MachineEventResponse(
        id=event.id,
        asset_id=asset_code,
        event_type=event.event_type,
        description=event.description,
        is_simulated=event.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
        event_timestamp=event.event_timestamp,
        metadata_json=event.metadata_json,
    )


def _error_log_to_response(error_log: ErrorLog, asset_code: str) -> ErrorLogResponse:
    return ErrorLogResponse(
        id=error_log.id,
        error_code=error_log.error_code,
        asset_id=asset_code if error_log.asset_id is not None else None,
        error_category=error_log.error_category,
        error_message=error_log.error_message,
        severity=error_log.severity,
        is_simulated=error_log.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
        occurred_at=error_log.occurred_at,
        metadata_json=error_log.metadata_json,
    )


def _maintenance_to_response(
    record: MaintenanceRecord,
    asset_code: str,
) -> MaintenanceRecordResponse:
    return MaintenanceRecordResponse(
        id=record.id,
        asset_id=asset_code,
        maintenance_type=record.maintenance_type,
        description=record.description,
        maintenance_date=record.maintenance_date,
        technician=record.technician,
        status=record.status,
        is_simulated=record.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
        created_at=record.created_at,
        metadata_json=record.metadata_json,
    )


def _run_result_to_response(
    result: SimulationRunResult,
    asset_code: str,
) -> SimulationExecutionResponse:
    latest_tick_readings = (
        result.readings_created[-len(SensorType) :] if result.readings_created else []
    )
    return SimulationExecutionResponse(
        asset_id=result.asset_id,
        fault_scenario=result.fault_scenario.value,
        ticks_generated=result.ticks_generated,
        readings_created=len(result.readings_created),
        alerts_triggered=len(result.alerts_triggered),
        alerts_resolved=result.alerts_resolved,
        is_simulated=True,
        data_origin=DATA_ORIGIN_SIMULATED,
        latest_readings=[_reading_to_response(r, asset_code) for r in latest_tick_readings],
    )


@router.get(
    "/status",
    response_model=AssetSimulatorStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def get_asset_status(
    _user: User = Depends(_require_telemetry_viewer),
    asset: Asset = Depends(enforce_machine_access),
    db: Session = Depends(get_db_dep),
) -> AssetSimulatorStatusResponse:
    """Return current simulator status and active alert count for an authorized asset."""
    return AssetSimulatorStatusResponse(**get_asset_simulator_status(db, asset))


@router.get(
    "/telemetry/latest",
    response_model=LatestTelemetryResponse,
    status_code=status.HTTP_200_OK,
)
async def read_latest_telemetry(
    _user: User = Depends(_require_telemetry_viewer),
    asset: Asset = Depends(enforce_machine_access),
    db: Session = Depends(get_db_dep),
) -> LatestTelemetryResponse:
    """Return the newest simulated readings across all five monitored sensor channels."""
    readings = get_latest_telemetry(db, asset)
    scenario = get_current_fault_scenario(db, asset)
    return LatestTelemetryResponse(
        asset_id=asset.asset_id,
        fault_scenario=scenario.value,
        is_simulated=True,
        data_origin=DATA_ORIGIN_SIMULATED,
        readings=[_reading_to_response(r, asset.asset_id) for r in readings],
    )


@router.get(
    "/telemetry/history",
    response_model=TelemetryHistoryResponse,
    status_code=status.HTTP_200_OK,
)
async def read_telemetry_history(
    sensor_type: SensorType | None = Query(default=None),
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(_require_telemetry_viewer),
    asset: Asset = Depends(enforce_machine_access),
    db: Session = Depends(get_db_dep),
) -> TelemetryHistoryResponse:
    """Return paginated simulated historical sensor readings for an authorized asset."""
    items, total = query_telemetry_history(
        db,
        asset,
        sensor_type=sensor_type,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
        offset=offset,
    )
    return TelemetryHistoryResponse(
        asset_id=asset.asset_id,
        total=total,
        limit=limit,
        offset=offset,
        is_simulated=True,
        data_origin=DATA_ORIGIN_SIMULATED,
        items=[_reading_to_response(r, asset.asset_id) for r in items],
    )


@router.get(
    "/alerts",
    response_model=AlertListResponse,
    status_code=status.HTTP_200_OK,
)
async def read_asset_alerts(
    status_filter: str | None = Query(default=None, alias="status", max_length=24),
    severity: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(_require_telemetry_viewer),
    asset: Asset = Depends(enforce_machine_access),
    db: Session = Depends(get_db_dep),
) -> AlertListResponse:
    """Return paginated operational alerts for an authorized asset."""
    items, total = query_alerts(
        db,
        asset,
        status_filter=status_filter,
        severity=severity,
        limit=limit,
        offset=offset,
    )
    return AlertListResponse(
        asset_id=asset.asset_id,
        total=total,
        limit=limit,
        offset=offset,
        is_simulated=True,
        data_origin=DATA_ORIGIN_SIMULATED,
        items=[_alert_to_response(a, asset.asset_id) for a in items],
    )


@router.get(
    "/events",
    response_model=MachineEventListResponse,
    status_code=status.HTTP_200_OK,
)
async def read_asset_events(
    event_type: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(_require_telemetry_viewer),
    asset: Asset = Depends(enforce_machine_access),
    db: Session = Depends(get_db_dep),
) -> MachineEventListResponse:
    """Return paginated operational machine events for an authorized asset."""
    items, total = query_machine_events(
        db,
        asset,
        event_type=event_type,
        limit=limit,
        offset=offset,
    )
    return MachineEventListResponse(
        asset_id=asset.asset_id,
        total=total,
        limit=limit,
        offset=offset,
        is_simulated=True,
        data_origin=DATA_ORIGIN_SIMULATED,
        items=[_event_to_response(e, asset.asset_id) for e in items],
    )


@router.get(
    "/error-logs",
    response_model=ErrorLogListResponse,
    status_code=status.HTTP_200_OK,
)
async def read_asset_error_logs(
    severity: str | None = Query(default=None, max_length=24),
    error_category: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(_require_telemetry_viewer),
    asset: Asset = Depends(enforce_machine_access),
    db: Session = Depends(get_db_dep),
) -> ErrorLogListResponse:
    """Return paginated equipment error logs for an authorized asset."""
    items, total = query_error_logs(
        db,
        asset,
        severity=severity,
        error_category=error_category,
        limit=limit,
        offset=offset,
    )
    return ErrorLogListResponse(
        asset_id=asset.asset_id,
        total=total,
        limit=limit,
        offset=offset,
        is_simulated=True,
        data_origin=DATA_ORIGIN_SIMULATED,
        items=[_error_log_to_response(e, asset.asset_id) for e in items],
    )


@router.get(
    "/maintenance",
    response_model=MaintenanceRecordListResponse,
    status_code=status.HTTP_200_OK,
)
async def read_asset_maintenance(
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(_require_telemetry_viewer),
    asset: Asset = Depends(enforce_machine_access),
    db: Session = Depends(get_db_dep),
) -> MaintenanceRecordListResponse:
    """Return paginated maintenance records for an authorized asset."""
    items, total = query_maintenance_records(
        db,
        asset,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return MaintenanceRecordListResponse(
        asset_id=asset.asset_id,
        total=total,
        limit=limit,
        offset=offset,
        is_simulated=True,
        data_origin=DATA_ORIGIN_SIMULATED,
        items=[_maintenance_to_response(m, asset.asset_id) for m in items],
    )


@router.post(
    "/faults",
    response_model=SimulationExecutionResponse,
    status_code=status.HTTP_200_OK,
)
async def inject_asset_fault(
    payload: FaultInjectRequest,
    current_user: User = Depends(_require_fault_injector),
    asset: Asset = Depends(enforce_machine_access),
    db: Session = Depends(get_db_dep),
) -> SimulationExecutionResponse:
    """Inject a simulated fault profile (ENGINEER with machine scope or ADMIN)."""
    result = inject_fault_scenario(
        db,
        asset,
        scenario=payload.fault_scenario,
        actor_user_id=current_user.id,
        tick_count=payload.tick_count,
    )
    return _run_result_to_response(result, asset.asset_id)


@router.post(
    "/faults/reset",
    response_model=SimulationExecutionResponse,
    status_code=status.HTTP_200_OK,
)
async def reset_asset_fault(
    current_user: User = Depends(_require_fault_injector),
    asset: Asset = Depends(enforce_machine_access),
    db: Session = Depends(get_db_dep),
) -> SimulationExecutionResponse:
    """Reset an asset back to NORMAL simulated operation (ENGINEER scoped or ADMIN)."""
    result = inject_fault_scenario(
        db,
        asset,
        scenario=FaultScenario.NORMAL,
        actor_user_id=current_user.id,
        tick_count=1,
    )
    return _run_result_to_response(result, asset.asset_id)


@router.post(
    "/telemetry/simulate",
    response_model=SimulationExecutionResponse,
    status_code=status.HTTP_200_OK,
)
async def trigger_simulation_ticks(
    payload: SimulateTicksRequest = Body(default_factory=SimulateTicksRequest),
    current_user: User = Depends(_require_fault_injector),
    asset: Asset = Depends(enforce_machine_access),
    db: Session = Depends(get_db_dep),
) -> SimulationExecutionResponse:
    """Generate deterministic simulated telemetry ticks for an authorized asset."""
    result = simulate_asset_ticks(
        db,
        asset,
        actor_user_id=current_user.id,
        tick_count=payload.tick_count,
        fault_scenario=payload.fault_scenario,
    )
    return _run_result_to_response(result, asset.asset_id)
