"""Mocked unit and ASGI tests for ModelRouter, /system/health, and /system/sovereignty."""

import json
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import Request

from app.ai import (
    AIProviderError,
    AITaskType,
    ModelRoute,
    ModelRouter,
    ProviderCapabilityNotImplementedError,
    TextGenerationRequest,
)
from app.core.config import Settings
from app.core.security import create_access_token
from app.db.session import get_db_dep
from app.main import create_app
from app.models.enums import UserRole
from tests.test_auth_api import _drive_coro, _FakeSession, _InMemoryAuthStore, _seed_user


def _asgi_get_with_auth(
    application: Any,
    path: str,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    req_headers = [
        (k.lower().encode("ascii"), v.encode("ascii")) for k, v in (headers or {}).items()
    ]

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg: dict[str, Any]) -> None:
        messages.append(msg)

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": req_headers,
        "scheme": "http",
        "server": ("testserver", 80),
    }
    _drive_coro(application(scope, receive, send))
    start = next(m for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return int(start["status"]), json.loads(body.decode("utf-8"))


def test_model_router_task_routing_and_extensibility(
    valid_test_settings: Settings,
) -> None:
    """ModelRouter routes tasks accurately and supports swapping/adding local providers."""
    captured_models: list[tuple[str, str]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_models.append((request.url.path, body["model"]))
        if request.url.path == "/api/chat":
            return httpx.Response(
                200,
                json={"model": body["model"], "message": {"role": "assistant", "content": "ok"}},
            )
        if request.url.path == "/api/embed":
            return httpx.Response(
                200,
                json={"model": body["model"], "embeddings": [[0.25, 0.75]]},
            )
        return httpx.Response(404, json={"error": "not found"})

    router = ModelRouter.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_handler),
    )
    gen_resp = _drive_coro(
        router.generate_for_task(
            AITaskType.DIAGNOSTIC_REASONING,
            TextGenerationRequest(prompt="Analyze CNC-001"),
        )
    )
    synth_resp = _drive_coro(
        router.generate_for_task(
            AITaskType.REPORT_SYNTHESIS,
            TextGenerationRequest(prompt="Synthesize report"),
        )
    )
    emb_resp = _drive_coro(router.embed(["spindle bearing wear"]))

    assert gen_resp.model == "qwen2.5:3b"
    assert synth_resp.model == "qwen2.5:3b"
    assert emb_resp.model == "nomic-embed-text"
    assert emb_resp.dimensions == 2
    assert captured_models == [
        ("/api/chat", "qwen2.5:3b"),
        ("/api/chat", "qwen2.5:3b"),
        ("/api/embed", "nomic-embed-text"),
    ]

    with pytest.raises(ProviderCapabilityNotImplementedError):
        router.resolve_route(AITaskType.OCR)
    with pytest.raises(ProviderCapabilityNotImplementedError):
        router.resolve_route(AITaskType.IMAGE_UNDERSTANDING)
    with pytest.raises(AIProviderError, match="modality"):
        router.get_text_provider(AITaskType.EMBEDDING)
    with pytest.raises(AIProviderError, match="modality"):
        router.get_embedding_provider(AITaskType.DIAGNOSTIC_REASONING)

    # Custom second local provider added via routes without modifying service logic
    custom_router = ModelRouter(
        text_providers=router._text_providers,
        embedding_providers=router._embedding_providers,
        routes={
            AITaskType.DIAGNOSTIC_REASONING: ModelRoute(
                task=AITaskType.DIAGNOSTIC_REASONING,
                provider_name="ollama",
                model_name="qwen2.5:7b-custom",
                modality="text_generation",
            )
        },
    )
    custom_resp = _drive_coro(
        custom_router.generate_for_task(
            AITaskType.DIAGNOSTIC_REASONING,
            TextGenerationRequest(prompt="Test custom model"),
        )
    )
    assert custom_resp.model == "qwen2.5:7b-custom"


def test_model_router_health_check_tag_matching_and_degradation(
    valid_test_settings: Settings,
) -> None:
    """Router normalizes implicit :latest tags and flags missing models or offline runtimes."""

    def _tags_ok(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"models": [{"name": "qwen2.5:3b"}, {"name": "nomic-embed-text:latest"}]},
        )

    router_ok = ModelRouter.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_tags_ok),
    )
    statuses, availability = _drive_coro(router_ok.check_health())
    assert statuses[0].reachable is True
    assert availability[AITaskType.DIAGNOSTIC_REASONING] is True
    assert availability[AITaskType.REPORT_SYNTHESIS] is True
    assert availability[AITaskType.EMBEDDING] is True

    # Missing configured embedding model reports False safely
    def _missing_embed(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": [{"name": "qwen2.5:3b"}]})

    router_missing = ModelRouter.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_missing_embed),
    )
    _, avail_missing = _drive_coro(router_missing.check_health())
    assert avail_missing[AITaskType.DIAGNOSTIC_REASONING] is True
    assert avail_missing[AITaskType.EMBEDDING] is False

    # Unreachable Ollama reports reachable=False without raising
    def _offline(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    router_down = ModelRouter.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_offline),
    )
    down_statuses, avail_down = _drive_coro(router_down.check_health())
    assert down_statuses[0].reachable is False
    assert all(flag is False for flag in avail_down.values())


def test_system_health_and_sovereignty_apis_auth_and_error_safety(
    valid_test_settings: Settings,
) -> None:
    """System health & sovereignty enforce auth, accurate degradation, and zero secret leaks."""
    store = _InMemoryAuthStore()
    viewer = _seed_user(
        store,
        email="viewer@plant.local",
        password="ViewerPassword123",
        role=UserRole.VIEWER,
        machine_ids=["CNC-001"],
    )
    viewer_tok, _ = create_access_token(
        subject=str(viewer.id), role=viewer.role, settings=valid_test_settings
    )

    app = create_app(settings_override=valid_test_settings)

    async def _override_db(request: Request) -> _FakeSession:
        existing: _FakeSession | None = getattr(request.state, "_db_session", None)
        if existing is not None:
            return existing
        session = _FakeSession(store)
        request.state._db_session = session
        return session

    app.dependency_overrides[get_db_dep] = _override_db

    # Healthy mocked DB + healthy mocked Ollama
    mock_conn = MagicMock()
    mock_conn.execute.return_value.scalar.return_value = 1
    mock_engine = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    def _tags_ok(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"models": [{"name": "qwen2.5:3b"}, {"name": "nomic-embed-text:latest"}]},
        )

    app.state.db_engine = mock_engine
    app.state.model_router = ModelRouter.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_tags_ok),
    )

    # 1. Unauthenticated requests rejected with 401 and recorded in AuditLog
    for path in (
        "/system/health",
        "/system/sovereignty",
        "/api/v1/system/health",
        "/api/v1/system/sovereignty",
    ):
        unauth_code, _ = _asgi_get_with_auth(app, path)
        assert unauth_code == 401
    assert any(a.action == "AUTH_TOKEN_REJECTED" for a in store.audit_logs)

    # 2. Authenticated VIEWER receives full healthy status on both /system/* and /api/v1/system/*
    for path in ("/system/health", "/api/v1/system/health"):
        code, body = _asgi_get_with_auth(
            app, path, headers={"Authorization": f"Bearer {viewer_tok}"}
        )
        assert code == 200
        assert body["status"] == "ok"
        assert body["database_status"] == "connected"
        assert body["ai_provider_reachable"] is True
        assert body["generation_model"] == "qwen2.5:3b"
        assert body["generation_model_available"] is True
        assert body["embedding_model"] == "nomic-embed-text"
        assert body["embedding_model_available"] is True
        assert body["local_inference_only"] is True
        assert body["multimodal_active"] is False
        assert body["ocr_active"] is False

    for path in ("/system/sovereignty", "/api/v1/system/sovereignty"):
        code, body = _asgi_get_with_auth(
            app, path, headers={"Authorization": f"Bearer {viewer_tok}"}
        )
        assert code == 200
        assert body["status"] == "enforced_local"
        assert body["on_premise_inference"] is True
        assert body["external_ai_providers_disabled"] is True
        assert body["external_api_egress_permitted"] is False
        assert body["read_only_advisory"] is True
        assert body["actuator_control_enabled"] is False
        assert body["llm_direct_db_access"] is False
        assert body["shell_execution_enabled"] is False
        assert body["agent_max_iterations"] == 5
        assert body["local_ai_provider_available"] is True
        assert body["local_models_installed_count"] == 2
        assert body["air_gapped_verified"] is False
        serialized = json.dumps(body)
        assert valid_test_settings.JWT_SECRET_KEY.get_secret_value() not in serialized
        assert "test_only_db_password" not in serialized

    # 3. Degraded when Ollama offline (and zero internal exceptions leaked)
    def _offline(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("secret_internal_ollama_host_refused")

    app.state.model_router = ModelRouter.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_offline),
    )
    deg_code, deg_body = _asgi_get_with_auth(
        app, "/system/health", headers={"Authorization": f"Bearer {viewer_tok}"}
    )
    sov_code, sov_body = _asgi_get_with_auth(
        app, "/system/sovereignty", headers={"Authorization": f"Bearer {viewer_tok}"}
    )
    assert deg_code == 200 and deg_body["status"] == "degraded"
    assert deg_body["ai_provider_reachable"] is False
    assert "secret_internal_ollama_host_refused" not in json.dumps(deg_body)
    assert sov_code == 200 and sov_body["status"] == "degraded_local_provider_unavailable"
    assert sov_body["local_ai_provider_available"] is False
