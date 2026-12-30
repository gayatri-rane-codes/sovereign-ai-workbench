"""FastAPI application factory, request correlation, safe error handling, and routers."""

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.ai import ModelRouter
from app.api.routes.admin_users import router as admin_users_router
from app.api.routes.assets import router as assets_router
from app.api.routes.audit import router as audit_router
from app.api.routes.auth import router as auth_router
from app.api.routes.diagnostics import router as diagnostics_router
from app.api.routes.health import router as health_router
from app.api.routes.knowledge_base import router as knowledge_base_router
from app.api.routes.system import router as system_router
from app.api.routes.telemetry import router as telemetry_router
from app.core.config import Settings, get_settings, get_settings_dep, redact_database_url
from app.core.logging import (
    configure_logging,
    get_request_id,
    reset_request_id,
    sanitize_request_id,
    set_request_id,
)
from app.db.session import create_db_engine, create_session_factory

logger = logging.getLogger(__name__)


class _RequestContextAndCleanupMiddleware:
    """Pure ASGI middleware managing request correlation IDs, logging, and DB session cleanup."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers") or [])
        raw_req_id = headers.get(b"x-request-id")
        decoded_req_id = raw_req_id.decode("ascii", errors="ignore") if raw_req_id else None
        request_id = sanitize_request_id(decoded_req_id)
        token = set_request_id(request_id)

        state = scope.setdefault("state", {})
        if isinstance(state, dict):
            state["request_id"] = request_id

        start_time = time.perf_counter()
        status_code = 500
        response_started = False

        async def _send_with_request_id(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = int(message.get("status", 500))
                raw_headers = list(message.get("headers") or [])
                has_header = any(k.lower() == b"x-request-id" for k, _ in raw_headers)
                if not has_header:
                    raw_headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": raw_headers}
            await send(message)

        try:
            await self.app(scope, receive, _send_with_request_id)
        except Exception as exc:
            logger.error(
                "Unhandled backend exception.",
                extra={
                    "request_id": request_id,
                    "path": scope.get("path", ""),
                    "method": scope.get("method", "UNKNOWN"),
                    "error_type": type(exc).__name__,
                },
            )
            if not response_started:
                error_response = JSONResponse(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    content={
                        "detail": "An internal server error occurred.",
                        "request_id": request_id,
                    },
                    headers={"X-Request-ID": request_id},
                )
                await error_response(scope, receive, _send_with_request_id)
        finally:
            duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
            logger.info(
                "HTTP request processed.",
                extra={
                    "request_id": request_id,
                    "method": scope.get("method", "UNKNOWN"),
                    "path": scope.get("path", ""),
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )
            if isinstance(state, dict):
                db_session = state.get("_db_session")
                if db_session is not None:
                    db_session.close()
            reset_request_id(token)


def _extract_request_id(request: Request) -> str:
    state_id = getattr(request.state, "request_id", None)
    if isinstance(state_id, str) and state_id:
        return state_id
    ctx_id = get_request_id()
    return ctx_id or sanitize_request_id(None)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    resolved_settings = settings_override or get_settings()
    configure_logging(log_level=resolved_settings.LOG_LEVEL, app_env=resolved_settings.APP_ENV)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.model_router = ModelRouter.from_settings(resolved_settings)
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

    @application.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        headers = dict(exc.headers or {})
        headers.setdefault("X-Request-ID", request_id)
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=headers,
        )

    @application.exception_handler(RequestValidationError)
    async def _validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        # Strip raw submitted `input` values so failed payloads never echo secrets/passwords.
        sanitized_errors = [
            {
                "type": err.get("type"),
                "loc": err.get("loc"),
                "msg": err.get("msg"),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": sanitized_errors, "request_id": request_id},
            headers={"X-Request-ID": request_id},
        )

    @application.exception_handler(Exception)
    async def _unhandled_exception_handler(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        logger.error(
            "Unhandled backend exception.",
            extra={
                "request_id": request_id,
                "path": request.url.path,
                "method": request.method,
                "error_type": type(exc).__name__,
            },
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "An internal server error occurred.",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    application.add_middleware(_RequestContextAndCleanupMiddleware)

    if settings_override is not None:

        async def _override_settings() -> Settings:
            return settings_override

        application.dependency_overrides[get_settings_dep] = _override_settings

    application.include_router(health_router)
    application.include_router(system_router)
    application.include_router(system_router, prefix="/api/v1")
    application.include_router(auth_router)
    application.include_router(admin_users_router)
    application.include_router(assets_router)
    application.include_router(audit_router)
    application.include_router(telemetry_router)
    application.include_router(diagnostics_router)
    application.include_router(knowledge_base_router)
    return application
