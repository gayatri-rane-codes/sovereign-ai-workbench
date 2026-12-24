"""Authenticated system health, model availability, and sovereignty status endpoints."""

from fastapi import APIRouter, Depends, Request, status

from app.ai import AITaskType, ModelRouter, get_model_router_dep
from app.core.config import Settings, get_settings_dep
from app.core.rbac import Capability, require_capability
from app.db.session import check_database_health
from app.models.user import User
from app.schemas.system import (
    ProviderStatusSummary,
    SovereigntyStatusResponse,
    SystemHealthResponse,
    TaskRouteStatus,
)

router = APIRouter(prefix="/system", tags=["system"])
_require_system_viewer = require_capability(Capability.VIEW_SYSTEM_HEALTH)


@router.get(
    "/health",
    response_model=SystemHealthResponse,
    status_code=status.HTTP_200_OK,
)
async def get_system_health(
    request: Request,
    _current_user: User = Depends(_require_system_viewer),
    settings: Settings = Depends(get_settings_dep),
    model_router: ModelRouter = Depends(get_model_router_dep),
) -> SystemHealthResponse:
    """Report actual backend, PostgreSQL, Ollama, and configured model availability."""
    engine = getattr(request.app.state, "db_engine", None)
    db_healthy, _ = check_database_health(engine)

    provider_statuses, task_availability = await model_router.check_health()
    ai_reachable = bool(provider_statuses) and all(p.reachable for p in provider_statuses)

    gen_available = task_availability.get(AITaskType.DIAGNOSTIC_REASONING, False) and (
        task_availability.get(AITaskType.REPORT_SYNTHESIS, False)
    )
    emb_available = task_availability.get(AITaskType.EMBEDDING, False)
    overall_ok = db_healthy and ai_reachable and gen_available and emb_available

    routes_summary = [
        TaskRouteStatus(
            task=route.task.value,
            provider=route.provider_name,
            configured_model=route.model_name,
            available=task_availability.get(task, False),
        )
        for task, route in sorted(
            model_router.configured_routes.items(),
            key=lambda item: item[0].value,
        )
    ]

    return SystemHealthResponse(
        status="ok" if overall_ok else "degraded",
        database_status="connected" if db_healthy else "unreachable",
        ai_provider_reachable=ai_reachable,
        generation_model=settings.OLLAMA_GENERATION_MODEL,
        generation_model_available=gen_available,
        embedding_model=settings.OLLAMA_EMBEDDING_MODEL,
        embedding_model_available=emb_available,
        providers=[
            ProviderStatusSummary(
                provider=p.provider,
                reachable=p.reachable,
                installed_models=p.installed_models,
                detail=p.detail,
            )
            for p in provider_statuses
        ],
        task_routes=routes_summary,
    )


@router.get(
    "/sovereignty",
    response_model=SovereigntyStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def get_sovereignty_status(
    _current_user: User = Depends(_require_system_viewer),
    settings: Settings = Depends(get_settings_dep),
    model_router: ModelRouter = Depends(get_model_router_dep),
) -> SovereigntyStatusResponse:
    """Report truthful local inference, no-external-AI, and read-only boundary status."""
    provider_statuses, _ = await model_router.check_health()
    ai_reachable = bool(provider_statuses) and all(p.reachable for p in provider_statuses)
    installed_count = sum(len(p.installed_models) for p in provider_statuses)
    provider_names = ",".join(p.provider for p in provider_statuses) or "ollama"

    return SovereigntyStatusResponse(
        status="enforced_local" if ai_reachable else "degraded_local_provider_unavailable",
        agent_max_iterations=settings.AGENT_MAX_ITERATIONS,
        local_provider_name=provider_names,
        local_ai_provider_available=ai_reachable,
        local_models_installed_count=installed_count,
    )
