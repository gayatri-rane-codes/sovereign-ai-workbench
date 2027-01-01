"""Implementations of the nine allowlisted read-only industrial diagnostic tools."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.registry import ToolDefinition, ToolHandlerOutput, ToolRegistry
from app.agent.schemas import (
    GetActiveAlertsInput,
    GetErrorLogsInput,
    GetLatestSensorDataInput,
    GetMachineEventsInput,
    GetMachineHealthInput,
    GetMachineStatusInput,
    GetMaintenanceHistoryInput,
    GetSensorHistoryInput,
    SearchKnowledgeBaseInput,
    ToolExecutionStatus,
)
from app.agent.security import sanitize_untrusted_text
from app.ai import ModelRouter
from app.core.config import get_settings
from app.core.rbac import Capability
from app.knowledge_base.retrieval import search_knowledge_base_chunks
from app.models.asset import Asset
from app.models.enums import AlertStatus, SensorType, SeverityLevel
from app.simulator import (
    ASSET_SENSOR_PROFILES,
    DATA_ORIGIN_SIMULATED,
    get_asset_simulator_status,
    get_current_fault_scenario,
    get_latest_telemetry,
    query_alerts,
    query_error_logs,
    query_machine_events,
    query_maintenance_records,
    query_telemetry_history,
)
from app.simulator.generator import evaluate_sensor_threshold


class AssetNotFoundError(Exception):
    """Raised when the requested industrial asset identifier does not exist."""


def _load_asset(db: Session, machine_id: str) -> Asset:
    asset = db.scalar(select(Asset).where(Asset.asset_id == machine_id))
    if asset is None:
        raise AssetNotFoundError(f"Asset '{machine_id}' not found.")
    return asset


async def _tool_get_machine_status(
    db: Session,
    args: GetMachineStatusInput,
) -> ToolHandlerOutput:
    asset = _load_asset(db, args.machine_id)
    summary = get_asset_simulator_status(db, asset)
    latest_ts = summary["latest_recorded_at"]
    return ToolHandlerOutput(
        data={
            "machine_id": asset.asset_id,
            "machine_name": asset.machine_name,
            "machine_type": asset.machine_type,
            "department": asset.department,
            "operational_status": asset.operational_status,
            "fault_scenario": summary["fault_scenario"],
            "active_alert_count": summary["active_alert_count"],
            "total_readings": summary["total_readings"],
            "latest_recorded_at": latest_ts.isoformat() if latest_ts is not None else None,
        },
        is_simulated=asset.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
    )


async def _tool_get_latest_sensor_data(
    db: Session,
    args: GetLatestSensorDataInput,
) -> ToolHandlerOutput:
    asset = _load_asset(db, args.machine_id)
    readings = get_latest_telemetry(db, asset)
    if args.sensor_type is not None:
        readings = [r for r in readings if r.sensor_type == args.sensor_type.value]
    scenario = get_current_fault_scenario(db, asset)
    return ToolHandlerOutput(
        data={
            "machine_id": asset.asset_id,
            "fault_scenario": scenario.value,
            "readings": [
                {
                    "id": r.id,
                    "sensor_type": r.sensor_type,
                    "value": r.value,
                    "unit": r.unit,
                    "fault_scenario": r.fault_scenario,
                    "recorded_at": r.recorded_at.isoformat(),
                    "is_simulated": r.is_simulated,
                    "data_origin": DATA_ORIGIN_SIMULATED,
                }
                for r in readings
            ],
        },
        is_simulated=asset.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
    )


async def _tool_get_sensor_history(
    db: Session,
    args: GetSensorHistoryInput,
) -> ToolHandlerOutput:
    asset = _load_asset(db, args.machine_id)
    items, total = query_telemetry_history(
        db,
        asset,
        sensor_type=args.sensor_type,
        start_time=args.start_time,
        end_time=args.end_time,
        limit=args.limit,
        offset=args.offset,
    )
    return ToolHandlerOutput(
        data={
            "machine_id": asset.asset_id,
            "total": total,
            "limit": args.limit,
            "offset": args.offset,
            "items": [
                {
                    "id": r.id,
                    "sensor_type": r.sensor_type,
                    "value": r.value,
                    "unit": r.unit,
                    "fault_scenario": r.fault_scenario,
                    "recorded_at": r.recorded_at.isoformat(),
                    "is_simulated": r.is_simulated,
                    "data_origin": DATA_ORIGIN_SIMULATED,
                }
                for r in items
            ],
        },
        is_simulated=asset.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
    )


async def _tool_get_active_alerts(
    db: Session,
    args: GetActiveAlertsInput,
) -> ToolHandlerOutput:
    asset = _load_asset(db, args.machine_id)
    items, total = query_alerts(
        db,
        asset,
        status_filter=AlertStatus.ACTIVE.value,
        severity=args.severity.value if args.severity is not None else None,
        limit=args.limit,
        offset=args.offset,
    )
    return ToolHandlerOutput(
        data={
            "machine_id": asset.asset_id,
            "total": total,
            "limit": args.limit,
            "offset": args.offset,
            "alerts": [
                {
                    "id": str(a.id),
                    "alert_type": a.alert_type,
                    "severity": a.severity,
                    "description": a.description,
                    "status": a.status,
                    "created_at": a.created_at.isoformat(),
                    "is_simulated": a.is_simulated,
                    "data_origin": DATA_ORIGIN_SIMULATED,
                }
                for a in items
            ],
        },
        is_simulated=asset.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
    )


async def _tool_get_machine_events(
    db: Session,
    args: GetMachineEventsInput,
) -> ToolHandlerOutput:
    asset = _load_asset(db, args.machine_id)
    items, total = query_machine_events(
        db,
        asset,
        event_type=args.event_type,
        limit=args.limit,
        offset=args.offset,
    )
    return ToolHandlerOutput(
        data={
            "machine_id": asset.asset_id,
            "total": total,
            "limit": args.limit,
            "offset": args.offset,
            "events": [
                {
                    "id": str(e.id),
                    "event_type": e.event_type,
                    "description": e.description,
                    "event_timestamp": e.event_timestamp.isoformat(),
                    "is_simulated": e.is_simulated,
                    "data_origin": DATA_ORIGIN_SIMULATED,
                }
                for e in items
            ],
        },
        is_simulated=asset.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
    )


async def _tool_get_error_logs(
    db: Session,
    args: GetErrorLogsInput,
) -> ToolHandlerOutput:
    asset = _load_asset(db, args.machine_id)
    items, total = query_error_logs(
        db,
        asset,
        severity=args.severity.value if args.severity is not None else None,
        error_category=args.error_category,
        limit=args.limit,
        offset=args.offset,
    )
    return ToolHandlerOutput(
        data={
            "machine_id": asset.asset_id,
            "total": total,
            "limit": args.limit,
            "offset": args.offset,
            "error_logs": [
                {
                    "id": str(err.id),
                    "error_code": err.error_code,
                    "error_category": err.error_category,
                    "error_message": err.error_message,
                    "severity": err.severity,
                    "occurred_at": err.occurred_at.isoformat(),
                    "is_simulated": err.is_simulated,
                    "data_origin": DATA_ORIGIN_SIMULATED,
                }
                for err in items
            ],
        },
        is_simulated=asset.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
    )


async def _tool_get_maintenance_history(
    db: Session,
    args: GetMaintenanceHistoryInput,
) -> ToolHandlerOutput:
    asset = _load_asset(db, args.machine_id)
    items, total = query_maintenance_records(
        db,
        asset,
        status_filter=args.status.value if args.status is not None else None,
        limit=args.limit,
        offset=args.offset,
    )
    return ToolHandlerOutput(
        data={
            "machine_id": asset.asset_id,
            "total": total,
            "limit": args.limit,
            "offset": args.offset,
            "maintenance_records": [
                {
                    "id": str(m.id),
                    "maintenance_type": m.maintenance_type,
                    "description": m.description,
                    "maintenance_date": m.maintenance_date.isoformat(),
                    "technician": m.technician,
                    "status": m.status,
                    "is_simulated": m.is_simulated,
                    "data_origin": DATA_ORIGIN_SIMULATED,
                }
                for m in items
            ],
        },
        is_simulated=asset.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
    )


async def _tool_get_machine_health(
    db: Session,
    args: GetMachineHealthInput,
) -> ToolHandlerOutput:
    asset = _load_asset(db, args.machine_id)
    summary = get_asset_simulator_status(db, asset)
    latest_readings = get_latest_telemetry(db, asset)
    active_alerts, active_total = query_alerts(
        db,
        asset,
        status_filter=AlertStatus.ACTIVE.value,
        limit=50,
        offset=0,
    )
    _, recent_error_total = query_error_logs(db, asset, limit=50, offset=0)

    sensor_evaluations: list[dict[str, object]] = []
    asset_profiles = ASSET_SENSOR_PROFILES.get(asset.asset_id, {})
    has_critical = any(a.severity == SeverityLevel.CRITICAL.value for a in active_alerts)
    has_warning = any(a.severity == SeverityLevel.WARNING.value for a in active_alerts)

    for reading in latest_readings:
        threshold_severity = SeverityLevel.INFO.value
        threshold_breached = False
        try:
            sensor_enum = SensorType(reading.sensor_type)
            profile = asset_profiles.get(sensor_enum)
            if profile is not None:
                eval_res = evaluate_sensor_threshold(asset.asset_id, profile, reading.value)
                threshold_severity = eval_res.severity.value
                threshold_breached = eval_res.breached
                if eval_res.severity == SeverityLevel.CRITICAL:
                    has_critical = True
                elif eval_res.severity == SeverityLevel.WARNING:
                    has_warning = True
        except ValueError:
            pass
        sensor_evaluations.append(
            {
                "sensor_type": reading.sensor_type,
                "value": reading.value,
                "unit": reading.unit,
                "severity": threshold_severity,
                "breached": threshold_breached,
                "recorded_at": reading.recorded_at.isoformat(),
            }
        )

    if not latest_readings and active_total == 0:
        health_state = "UNKNOWN"
    elif has_critical:
        health_state = "CRITICAL"
    elif has_warning:
        health_state = "WARNING"
    else:
        health_state = "HEALTHY"

    latest_ts = summary["latest_recorded_at"]
    return ToolHandlerOutput(
        data={
            "machine_id": asset.asset_id,
            "health_state": health_state,
            "fault_scenario": summary["fault_scenario"],
            "active_alert_count": active_total,
            "critical_alert_count": sum(
                1 for a in active_alerts if a.severity == SeverityLevel.CRITICAL.value
            ),
            "warning_alert_count": sum(
                1 for a in active_alerts if a.severity == SeverityLevel.WARNING.value
            ),
            "recent_error_count": recent_error_total,
            "total_readings": summary["total_readings"],
            "latest_recorded_at": latest_ts.isoformat() if latest_ts is not None else None,
            "sensor_evaluations": sensor_evaluations,
        },
        is_simulated=asset.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED,
    )


async def _tool_search_knowledge_base(
    context: Any,
    args: SearchKnowledgeBaseInput,
) -> ToolHandlerOutput:
    """Execute permission-aware local Knowledge Base retrieval locked to target_machine_id."""
    if context.current_user is None or not context.target_machine_id:
        raise ValueError("Authenticated user and bound target_machine_id are required.")

    locked_machine_id = str(context.target_machine_id).strip().upper()
    settings = getattr(context, "settings", None) or get_settings()
    model_router = getattr(context, "model_router", None) or ModelRouter.from_settings(settings)

    search_response = await search_knowledge_base_chunks(
        context.db,
        current_user=context.current_user,
        model_router=model_router,
        query=args.query,
        machine_id=locked_machine_id,
        top_k=args.top_k,
        request_path="agent_tool:search_knowledge_base",
        commit_audit=bool(getattr(context, "commit_audit", True)),
    )

    formatted_results: list[dict[str, Any]] = []
    any_flagged = False
    for hit in search_response.results:
        sanitized_excerpt = sanitize_untrusted_text(hit.excerpt, max_length=1500)
        if sanitized_excerpt.flagged:
            any_flagged = True
        citation_data = hit.citation.model_dump(mode="json")
        formatted_results.append(
            {
                "excerpt": sanitized_excerpt.cleaned_text,
                "untrusted_content": True,
                "relevance_score": hit.relevance_score,
                "cosine_distance": hit.cosine_distance,
                "citation": citation_data,
            }
        )

    return ToolHandlerOutput(
        data={
            "implemented": True,
            "query": search_response.query,
            "machine_id": locked_machine_id,
            "top_k": search_response.top_k,
            "total_results": search_response.total_results,
            "embedding_model": search_response.embedding_model,
            "embedding_dimensions": search_response.embedding_dimensions,
            "untrusted_content_sanitized": any_flagged,
            "results": formatted_results,
        },
        status=ToolExecutionStatus.SUCCESS,
        is_simulated=False,
        data_origin="LOCAL_KNOWLEDGE_BASE",
    )


def create_default_tool_registry() -> ToolRegistry:
    """Construct and return the strict 9-tool read-only diagnostic registry."""
    registry = ToolRegistry()
    definitions = (
        ToolDefinition(
            name="get_machine_status",
            description="Retrieve current simulator status, fault profile, and reading count.",
            args_schema=GetMachineStatusInput,
            handler=_tool_get_machine_status,
            read_only=True,
            required_capability=Capability.VIEW_ASSETS_TELEMETRY,
        ),
        ToolDefinition(
            name="get_latest_sensor_data",
            description="Retrieve the latest simulated readings across monitored sensor channels.",
            args_schema=GetLatestSensorDataInput,
            handler=_tool_get_latest_sensor_data,
            read_only=True,
            required_capability=Capability.VIEW_ASSETS_TELEMETRY,
        ),
        ToolDefinition(
            name="get_sensor_history",
            description="Query historical simulated telemetry readings with optional filters.",
            args_schema=GetSensorHistoryInput,
            handler=_tool_get_sensor_history,
            read_only=True,
            required_capability=Capability.VIEW_ASSETS_TELEMETRY,
        ),
        ToolDefinition(
            name="get_active_alerts",
            description="Retrieve currently active operational alerts for an industrial asset.",
            args_schema=GetActiveAlertsInput,
            handler=_tool_get_active_alerts,
            read_only=True,
            required_capability=Capability.VIEW_ASSETS_TELEMETRY,
        ),
        ToolDefinition(
            name="get_machine_events",
            description="Retrieve recorded operational machine events for an industrial asset.",
            args_schema=GetMachineEventsInput,
            handler=_tool_get_machine_events,
            read_only=True,
            required_capability=Capability.VIEW_ASSETS_TELEMETRY,
        ),
        ToolDefinition(
            name="get_error_logs",
            description="Retrieve recorded equipment and simulated diagnostic error logs.",
            args_schema=GetErrorLogsInput,
            handler=_tool_get_error_logs,
            read_only=True,
            required_capability=Capability.VIEW_ASSETS_TELEMETRY,
        ),
        ToolDefinition(
            name="get_maintenance_history",
            description="Retrieve scheduled and completed maintenance records for an asset.",
            args_schema=GetMaintenanceHistoryInput,
            handler=_tool_get_maintenance_history,
            read_only=True,
            required_capability=Capability.VIEW_ASSETS_TELEMETRY,
        ),
        ToolDefinition(
            name="get_machine_health",
            description="Compute factual health state from latest telemetry thresholds and alerts.",
            args_schema=GetMachineHealthInput,
            handler=_tool_get_machine_health,
            read_only=True,
            required_capability=Capability.RUN_AGENTIC_DIAGNOSTICS,
        ),
        ToolDefinition(
            name="search_knowledge_base",
            description=(
                "Search authorized indexed Knowledge Base documents with deterministic citations."
            ),
            args_schema=SearchKnowledgeBaseInput,
            handler=_tool_search_knowledge_base,
            read_only=True,
            required_capability=Capability.SEARCH_KNOWLEDGE_BASE,
            accepts_context=True,
        ),
    )
    for definition in definitions:
        registry.register(definition)
    return registry
