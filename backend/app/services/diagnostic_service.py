"""Service layer coordinating bounded diagnostic execution and session persistence."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.agent.executor import ToolExecutionContext, ToolExecutor
from app.agent.planner import MAX_ITERATIONS, BoundedReActPlanner
from app.ai.router import ModelRouter
from app.core.config import Settings
from app.models.asset import Asset
from app.models.diagnostic import DiagnosticSession, DiagnosticTrace
from app.models.enums import DiagnosticSessionStatus
from app.models.user import User
from app.services.audit_service import record_audit_event

_TERMINAL_STATUSES: frozenset[DiagnosticSessionStatus] = frozenset(
    {
        DiagnosticSessionStatus.COMPLETED,
        DiagnosticSessionStatus.FAILED,
        DiagnosticSessionStatus.MAX_ITERATIONS_REACHED,
    }
)


async def create_and_run_diagnostic_session(
    *,
    db: Session,
    settings: Settings,
    model_router: ModelRouter,
    asset: Asset,
    current_user: User,
    diagnostic_query: str,
    tool_executor: ToolExecutor | None = None,
) -> DiagnosticSession:
    """Create a persistent diagnostic session, run BoundedReActPlanner, and persist safe traces."""
    effective_max_iterations = min(int(settings.AGENT_MAX_ITERATIONS), MAX_ITERATIONS)

    session_row = DiagnosticSession(
        asset_id=asset.id,
        target_machine_id=asset.asset_id,
        created_by_user_id=current_user.id,
        diagnostic_query=diagnostic_query,
        status=DiagnosticSessionStatus.PENDING.value,
        iteration_count=0,
        max_iterations=effective_max_iterations,
        is_simulated=asset.is_simulated,
    )
    db.add(session_row)
    db.flush()

    session_row.status = DiagnosticSessionStatus.RUNNING.value
    db.commit()
    db.refresh(session_row)

    executor = tool_executor if tool_executor is not None else ToolExecutor.from_settings(settings)
    planner = BoundedReActPlanner(
        model_router=model_router,
        tool_executor=executor,
        max_iterations=effective_max_iterations,
    )

    outcome = await planner.run(
        target_machine_id=asset.asset_id,
        diagnostic_query=diagnostic_query,
        tool_context=ToolExecutionContext(
            db=db,
            current_user=current_user,
            target_machine_id=asset.asset_id,
            session_id=session_row.id,
            model_router=model_router,
            settings=settings,
        ),
    )

    if outcome.status not in _TERMINAL_STATUSES:
        raise RuntimeError(f"Invalid terminal diagnostic session status: {outcome.status}")

    for trace in outcome.traces:
        db.add(
            DiagnosticTrace(
                session_id=session_row.id,
                iteration_number=trace.iteration_number,
                tool_name=trace.tool_name,
                sanitized_args=trace.sanitized_args,
                status=trace.status,
                duration_ms=trace.duration_ms,
                result_summary=trace.result_summary,
                error_category=trace.error_category,
                created_at=trace.created_at,
            )
        )

    session_row.status = outcome.status.value
    session_row.iteration_count = outcome.iteration_count
    session_row.final_report_json = (
        outcome.final_report.model_dump() if outcome.final_report is not None else None
    )
    session_row.error_category = outcome.error_category
    session_row.error_message = outcome.error_message
    session_row.completed_at = datetime.now(UTC)

    for inj_event in outcome.injection_events:
        record_audit_event(
            db,
            action="AGENT_PROMPT_INJECTION_SANITIZED",
            resource_type="diagnostic_session",
            resource_id=str(session_row.id),
            user_id=current_user.id if current_user is not None else None,
            outcome="SANITIZED",
            metadata={
                "target_machine_id": asset.asset_id,
                **inj_event,
            },
            commit=False,
        )

    record_audit_event(
        db,
        action="DIAGNOSTIC_SESSION_EXECUTED",
        resource_type="diagnostic_session",
        resource_id=str(session_row.id),
        user_id=current_user.id if current_user is not None else None,
        outcome="SUCCESS"
        if outcome.status == DiagnosticSessionStatus.COMPLETED
        else outcome.status.value,
        metadata={
            "target_machine_id": asset.asset_id,
            "iteration_count": outcome.iteration_count,
            "trace_count": len(outcome.traces),
            "status": outcome.status.value,
        },
        commit=False,
    )

    db.commit()
    return get_diagnostic_session(db, session_row.id) or session_row


def get_diagnostic_session(db: Session, session_id: uuid.UUID) -> DiagnosticSession | None:
    """Fetch a diagnostic session along with its ordered operational traces."""
    stmt = (
        select(DiagnosticSession)
        .options(selectinload(DiagnosticSession.traces))
        .where(DiagnosticSession.id == session_id)
    )
    return db.scalar(stmt)
