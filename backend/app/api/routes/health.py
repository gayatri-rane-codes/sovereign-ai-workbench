"""Health and database readiness endpoints."""

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse

from app.core.config import Settings, get_settings_dep
from app.db.session import check_database_health
from app.schemas.health import DatabaseHealthResponse, HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, status_code=status.HTTP_200_OK)
async def health_check(settings: Settings = Depends(get_settings_dep)) -> HealthResponse:
    """Return API process liveness without assuming database availability."""
    return HealthResponse(
        status="ok",
        service=settings.APP_NAME,
        environment=settings.APP_ENV,
        message="Backend service is running. Use /health/db to verify PostgreSQL connectivity.",
    )


@router.get(
    "/health/db",
    response_model=DatabaseHealthResponse,
    responses={
        status.HTTP_200_OK: {"model": DatabaseHealthResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": DatabaseHealthResponse},
    },
)
async def database_health_check(request: Request) -> JSONResponse:
    """Run a genuine `SELECT 1` connectivity check against PostgreSQL."""
    engine = getattr(request.app.state, "db_engine", None)
    is_healthy, detail = check_database_health(engine)

    if is_healthy:
        payload = DatabaseHealthResponse(
            status="ok",
            database="connected",
            detail=detail,
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=payload.model_dump())

    payload = DatabaseHealthResponse(
        status="unavailable",
        database="unreachable",
        detail=detail,
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=payload.model_dump(),
    )
