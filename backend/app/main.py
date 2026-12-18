"""FastAPI application factory and entrypoint for Sovereign AI Workbench."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes.health import router as health_router
from app.core.config import Settings, get_settings, get_settings_dep, redact_database_url
from app.core.logging import configure_logging
from app.db.session import create_db_engine, create_session_factory

logger = logging.getLogger(__name__)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    resolved_settings = settings_override or get_settings()
    configure_logging(log_level=resolved_settings.LOG_LEVEL, app_env=resolved_settings.APP_ENV)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        engine = None
        try:
            engine = create_db_engine(resolved_settings.sqlalchemy_database_url)
            application.state.db_engine = engine
            application.state.db_session_factory = create_session_factory(engine)
            logger.info(
                "Backend application started.",
                extra={
                    "app_env": resolved_settings.APP_ENV,
                    "database_url": redact_database_url(resolved_settings.sqlalchemy_database_url),
                },
            )
        except Exception as exc:
            application.state.db_engine = None
            application.state.db_session_factory = None
            logger.error(
                "Failed to initialize database engine at startup.",
                extra={"error_type": type(exc).__name__},
            )

        try:
            yield
        finally:
            if engine is not None:
                engine.dispose()
                logger.info("Database engine disposed cleanly.")

    application = FastAPI(
        title=resolved_settings.APP_NAME,
        version="0.1.0",
        docs_url="/docs" if resolved_settings.APP_ENV != "production" else None,
        redoc_url=None,
        lifespan=lifespan,
    )

    if settings_override is not None:

        async def _override_settings() -> Settings:
            return settings_override

        application.dependency_overrides[get_settings_dep] = _override_settings

    application.include_router(health_router)
    return application


app = create_app()
