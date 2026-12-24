"""Genuine live integration tests for ModelRouter, /system/health, and /system/sovereignty."""

import asyncio
import json
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic.config import Config
from fastapi import FastAPI
from psycopg import sql

from alembic import command
from app.ai import AITaskType, ModelRouter, TextGenerationRequest
from app.core.config import Settings
from app.core.security import hash_password
from app.db.seed import seed_initial_assets
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.enums import UserRole
from app.models.user import User

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEMP_DB_NAME = "sovereign_workbench_system_test"


async def _asgi_request_async(
    application: FastAPI,
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    raw_body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    req_headers: list[tuple[bytes, bytes]] = []
    if json_body is not None:
        req_headers.append((b"content-type", b"application/json"))
    for key, val in (headers or {}).items():
        req_headers.append((key.lower().encode("ascii"), val.encode("ascii")))

    messages: list[dict[str, Any]] = []
    sent_body = False

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg: dict[str, Any]) -> None:
        messages.append(msg)

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": req_headers,
        "scheme": "http",
        "server": ("testserver", 80),
    }
    await application(scope, receive, send)
    start = next(m for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return int(start["status"]), json.loads(body.decode("utf-8"))


@pytest.mark.ollama
def test_live_model_router_generation_and_embeddings() -> None:
    """Verify ModelRouter task routing against the live local Ollama runtime."""
    settings = Settings()
    router = ModelRouter.from_settings(settings)

    async def _run() -> None:
        statuses, availability = await router.check_health()
        assert len(statuses) == 1
        assert statuses[0].reachable is True
        assert availability[AITaskType.DIAGNOSTIC_REASONING] is True
        assert availability[AITaskType.REPORT_SYNTHESIS] is True
        assert availability[AITaskType.EMBEDDING] is True

        reasoning_resp = await router.generate_for_task(
            AITaskType.DIAGNOSTIC_REASONING,
            TextGenerationRequest(
                system_prompt="Reply with one short word: READY.",
                prompt="Confirm diagnostic reasoning model status.",
                temperature=0.0,
                max_tokens=16,
            ),
        )
        assert reasoning_resp.model == settings.OLLAMA_GENERATION_MODEL
        assert reasoning_resp.content.strip() != ""

        emb_resp = await router.embed(["Hydraulic press pressure drop inspection"])
        assert emb_resp.model == settings.OLLAMA_EMBEDDING_MODEL
        assert emb_resp.dimensions == 768

    asyncio.run(_run())


@pytest.mark.postgres
@pytest.mark.ollama
def test_live_system_health_and_sovereignty_against_postgres_and_ollama() -> None:
    """Verify /system/health and /system/sovereignty against live PostgreSQL and Ollama."""
    base_settings = Settings()
    admin_dsn = (
        f"postgresql://{base_settings.POSTGRES_USER}:{base_settings.POSTGRES_PASSWORD.get_secret_value()}"
        f"@{base_settings.POSTGRES_HOST}:{base_settings.POSTGRES_PORT}/{base_settings.POSTGRES_DB}"
    )
    test_db_url = (
        f"postgresql+psycopg://{base_settings.POSTGRES_USER}:"
        f"{base_settings.POSTGRES_PASSWORD.get_secret_value()}"
        f"@{base_settings.POSTGRES_HOST}:{base_settings.POSTGRES_PORT}/{TEMP_DB_NAME}"
    )

    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(TEMP_DB_NAME)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEMP_DB_NAME)))

    try:
        alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", test_db_url)
        command.upgrade(alembic_cfg, "head")

        engine = create_db_engine(test_db_url)
        session_factory = create_session_factory(engine)
        try:
            with session_factory() as db:
                with db.begin():
                    seed_initial_assets(db)
                    db.add(
                        User(
                            name="System Viewer",
                            email="sys.viewer@plant.local",
                            department="Operations",
                            role=UserRole.VIEWER.value,
                            hashed_password=hash_password("SystemViewerPass123"),
                            is_active=True,
                        )
                    )
        finally:
            engine.dispose()

        test_settings = Settings(
            _env_file=None,
            APP_NAME="Sovereign AI Workbench Live System Test",
            APP_ENV="testing",
            JWT_SECRET_KEY="live-system-endpoint-test-jwt-secret-key-at-least-32",
            POSTGRES_DB=TEMP_DB_NAME,
            POSTGRES_USER=base_settings.POSTGRES_USER,
            POSTGRES_PASSWORD=base_settings.POSTGRES_PASSWORD.get_secret_value(),
            POSTGRES_HOST=base_settings.POSTGRES_HOST,
            POSTGRES_PORT=base_settings.POSTGRES_PORT,
            DATABASE_URL=test_db_url,
            OLLAMA_BASE_URL=base_settings.OLLAMA_BASE_URL,
            OLLAMA_GENERATION_MODEL=base_settings.OLLAMA_GENERATION_MODEL,
            OLLAMA_EMBEDDING_MODEL=base_settings.OLLAMA_EMBEDDING_MODEL,
        )
        app = create_app(settings_override=test_settings)

        async def _exercise() -> None:
            async with app.router.lifespan_context(app):
                _, tok_body = await _asgi_request_async(
                    app,
                    "POST",
                    "/api/v1/auth/login",
                    json_body={
                        "email": "sys.viewer@plant.local",
                        "password": "SystemViewerPass123",
                    },
                )
                tok = tok_body["access_token"]

                s_health, health_body = await _asgi_request_async(
                    app,
                    "GET",
                    "/system/health",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert s_health == 200
                assert health_body["status"] == "ok"
                assert health_body["database_status"] == "connected"
                assert health_body["ai_provider_reachable"] is True
                assert health_body["generation_model_available"] is True
                assert health_body["embedding_model_available"] is True
                assert health_body["multimodal_active"] is False

                s_sov, sov_body = await _asgi_request_async(
                    app,
                    "GET",
                    "/system/sovereignty",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert s_sov == 200
                assert sov_body["status"] == "enforced_local"
                assert sov_body["on_premise_inference"] is True
                assert sov_body["external_ai_providers_disabled"] is True
                assert sov_body["read_only_advisory"] is True
                assert sov_body["air_gapped_verified"] is False
                assert sov_body["local_models_installed_count"] >= 2

        asyncio.run(_exercise())
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (TEMP_DB_NAME,),
            )
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(TEMP_DB_NAME)))
