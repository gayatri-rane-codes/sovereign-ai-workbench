"""RBAC- and machine-scope-protected bounded diagnostic session API endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import ModelRouter
from app.ai.router import get_model_router_dep
from app.core.config import Settings, get_settings_dep
from app.core.rbac import (
    Capability,
    get_authorized_machine_ids,
    require_capability,
)
from app.db.session import get_db_dep
from app.models.asset import Asset
from app.models.diagnostic import DiagnosticSession
from app.models.enums import DiagnosticSessionStatus, UserRole
from app.models.user import User
from app.schemas.diagnostic import (
    DiagnosticReport,
    DiagnosticSessionCreateRequest,
    DiagnosticSessionResponse,
    DiagnosticTraceResponse,
)
from app.services.audit_service import record_audit_event
from app.services.diagnostic_service import (
    create_and_run_diagnostic_session,
    get_diagnostic_session,
)
from app.simulator import DATA_ORIGIN_SIMULATED

router = APIRouter(prefix="/api/v1/diagnostic-sessions", tags=["diagnostics"])

_require_diagnostics_runner = require_capability(Capability.RUN_AGENTIC_DIAGNOSTICS)


def _session_to_response(session_row: DiagnosticSession) -> DiagnosticSessionResponse:
    report = (
        DiagnosticReport.model_validate(session_row.final_report_json)
        if session_row.final_report_json is not None
        else None
    )
    ordered_traces = sorted(
        session_row.traces,
        key=lambda t: (t.iteration_number, t.created_at),
    )
    return DiagnosticSessionResponse(
        id=session_row.id,
        asset_id=session_row.asset_id,
        target_machine_id=session_row.target_machine_id,
        created_by_user_id=session_row.created_by_user_id,
        diagnostic_query=session_row.diagnostic_query,
        status=DiagnosticSessionStatus(session_row.status),
        iteration_count=session_row.iteration_count,
        max_iterations=session_row.max_iterations,
        final_report=report,
        error_category=session_row.error_category,
        error_message=session_row.error_message,
        is_simulated=session_row.is_simulated,
        data_origin=DATA_ORIGIN_SIMULATED if session_row.is_simulated else "ON_PREMISE",
        created_at=session_row.created_at,
        updated_at=session_row.updated_at,
        completed_at=session_row.completed_at,
        traces=[
            DiagnosticTraceResponse(
                id=trace.id,
                iteration_number=trace.iteration_number,
                tool_name=trace.tool_name,
                sanitized_args=trace.sanitized_args,
                status=trace.status,
                duration_ms=trace.duration_ms,
                result_summary=trace.result_summary,
                error_category=trace.error_category,
                created_at=trace.created_at,
            )
            for trace in ordered_traces
        ],
    )


def _resolve_authorized_target_asset(
    *,
    db: Session,
    request: Request,
    current_user: User,
    target_machine_id: str,
) -> Asset:
    asset = db.scalar(select(Asset).where(Asset.asset_id == target_machine_id))

    if current_user.role == UserRole.ADMIN.value:
        if asset is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Requested industrial asset was not found.",
            )
        return asset

    authorized_ids = set(get_authorized_machine_ids(current_user))
    if asset is None or asset.asset_id not in authorized_ids:
        record_audit_event(
            db,
            action="MACHINE_ACCESS_DENIED",
            resource_type="asset",
            resource_id=target_machine_id,
            user_id=current_user.id,
            outcome="DENIED",
            metadata={
                "user_role": current_user.role,
                "path": request.url.path,
                "asset_exists": asset is not None,
            },
            commit=True,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access to the requested machine is denied.",
        )
    return asset


@router.post(
    "",
    response_model=DiagnosticSessionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_diagnostic_session(
    payload: DiagnosticSessionCreateRequest,
    request: Request,
    current_user: User = Depends(_require_diagnostics_runner),
    db: Session = Depends(get_db_dep),
    settings: Settings = Depends(get_settings_dep),
    model_router: ModelRouter = Depends(get_model_router_dep),
) -> DiagnosticSessionResponse:
    """Create and execute a bounded read-only ReAct diagnostic session for an authorized asset."""
    asset = _resolve_authorized_target_asset(
        db=db,
        request=request,
        current_user=current_user,
        target_machine_id=payload.target_machine_id,
    )
    session_row = await create_and_run_diagnostic_session(
        db=db,
        settings=settings,
        model_router=model_router,
        asset=asset,
        current_user=current_user,
        diagnostic_query=payload.diagnostic_query,
    )
    return _session_to_response(session_row)


@router.get(
    "/{session_id}",
    response_model=DiagnosticSessionResponse,
    status_code=status.HTTP_200_OK,
)
async def read_diagnostic_session(
    session_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(_require_diagnostics_runner),
    db: Session = Depends(get_db_dep),
) -> DiagnosticSessionResponse:
    """Retrieve a persisted diagnostic session and its sanitized operational traces."""
    session_row = get_diagnostic_session(db, session_id)
    if session_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested diagnostic session was not found.",
        )

    if current_user.role != UserRole.ADMIN.value:
        authorized_ids = set(get_authorized_machine_ids(current_user))
        if session_row.target_machine_id not in authorized_ids:
            record_audit_event(
                db,
                action="MACHINE_ACCESS_DENIED",
                resource_type="diagnostic_session",
                resource_id=str(session_id),
                user_id=current_user.id,
                outcome="DENIED",
                metadata={
                    "user_role": current_user.role,
                    "target_machine_id": session_row.target_machine_id,
                    "path": request.url.path,
                },
                commit=True,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access to the requested diagnostic session is denied.",
            )

    return _session_to_response(session_row)
