"""Isolated unit tests for AI provider interfaces, OllamaProvider, error mapping, and config."""

import json
import logging
from collections.abc import Coroutine
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.ai import (
    EmbeddingProvider,
    EmbeddingRequest,
    MultimodalVisionProvider,
    OCRProvider,
    OllamaProvider,
    ProviderConnectionError,
    ProviderModelNotFoundError,
    ProviderResponseError,
    ProviderTimeoutError,
    TextGenerationProvider,
    TextGenerationRequest,
)
from app.core.config import Settings


def _drive_coro(coro: Coroutine[Any, Any, Any]) -> Any:
    try:
        while True:
            coro.send(None)
    except StopIteration as stop:
        return stop.value


def test_provider_abstractions_and_future_multimodal_flags() -> None:
    """OllamaProvider implements both core interfaces; multimodal interfaces stay unimplemented."""
    assert issubclass(OllamaProvider, TextGenerationProvider)
    assert issubclass(OllamaProvider, EmbeddingProvider)
    assert MultimodalVisionProvider.is_implemented is False
    assert OCRProvider.is_implemented is False


def test_request_schemas_reject_empty_inputs() -> None:
    """TextGenerationRequest and EmbeddingRequest reject missing/blank content."""
    with pytest.raises(ValidationError):
        TextGenerationRequest(prompt="   ")
    with pytest.raises(ValidationError):
        EmbeddingRequest(texts=[])
    with pytest.raises(ValidationError):
        EmbeddingRequest(texts=["valid text", "   "])


def test_settings_reject_external_cloud_ai_and_embedded_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings block external cloud AI APIs and embedded URL credentials."""
    base_env = {
        "APP_NAME": "Sovereign AI Workbench",
        "APP_ENV": "testing",
        "JWT_SECRET_KEY": "test-only-secret-key-with-sufficient-length",
        "POSTGRES_DB": "sovereign_workbench",
        "POSTGRES_USER": "workbench_app",
        "POSTGRES_PASSWORD": "test_password_value",
        "DATABASE_URL": "postgresql://workbench_app:test_password_value@127.0.0.1:5432/sovereign_workbench",
    }
    for bad_url in (
        "https://api.openai.com/v1",
        "https://api.anthropic.com",
        "http://user:secret@127.0.0.1:11434",
    ):
        for k, v in base_env.items():
            monkeypatch.setenv(k, v)
        monkeypatch.setenv("OLLAMA_BASE_URL", bad_url)
        with pytest.raises(ValidationError):
            Settings(_env_file=None)


def test_ollama_generate_text_tool_calls_and_json_via_mock_transport(
    valid_test_settings: Settings,
) -> None:
    """OllamaProvider correctly serializes /api/chat payloads and parses text + tool calls."""
    captured_requests: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append({"path": request.url.path, "body": body})
        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "message": {
                    "role": "assistant",
                    "content": '{"tool_name": "get_latest_sensor_data"}',
                    "tool_calls": [
                        {
                            "function": {
                                "name": "get_latest_sensor_data",
                                "arguments": '{"machine_id": "CNC-001"}',
                            }
                        }
                    ],
                },
                "done_reason": "stop",
                "prompt_eval_count": 42,
                "eval_count": 15,
                "total_duration": 125_000_000,
            },
        )

    provider = OllamaProvider.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_handler),
    )
    resp = _drive_coro(
        provider.generate(
            TextGenerationRequest(
                system_prompt="Be concise.",
                prompt="Check CNC-001.",
                json_schema="json",
            )
        )
    )

    assert captured_requests[0]["path"] == "/api/chat"
    assert captured_requests[0]["body"]["model"] == "qwen2.5:3b"
    assert captured_requests[0]["body"]["stream"] is False
    assert captured_requests[0]["body"]["format"] == "json"
    assert resp.provider == "ollama"
    assert resp.model == "qwen2.5:3b"
    assert resp.tool_calls[0].name == "get_latest_sensor_data"
    assert resp.tool_calls[0].arguments == {"machine_id": "CNC-001"}
    assert resp.total_duration_ms == 125.0


def test_ollama_embed_and_health_check_via_mock_transport(
    valid_test_settings: Settings,
) -> None:
    """OllamaProvider generates embeddings and reports health cleanly."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/embed":
            return httpx.Response(
                200,
                json={
                    "model": "nomic-embed-text",
                    "embeddings": [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]],
                    "total_duration": 50_000_000,
                },
            )
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "qwen2.5:3b"}, {"name": "nomic-embed-text:latest"}]},
            )
        return httpx.Response(404, json={"error": "unexpected route"})

    provider = OllamaProvider.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_handler),
    )
    emb = _drive_coro(provider.embed(EmbeddingRequest(texts=["bearing heat", "coolant flow"])))
    health = _drive_coro(provider.health_check())

    assert emb.dimensions == 3
    assert len(emb.embeddings) == 2
    assert emb.model == "nomic-embed-text"
    assert health.reachable is True
    assert health.installed_models == ["nomic-embed-text:latest", "qwen2.5:3b"]


def test_ollama_handles_offline_timeouts_missing_model_and_malformed_json(
    valid_test_settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Connection errors, timeouts, 404 models, and malformed payloads raise safe domain errors."""

    def _connect_err(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused to http://internal-secret:11434")

    offline_provider = OllamaProvider.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_connect_err),
    )
    with caplog.at_level(logging.WARNING):
        with pytest.raises(ProviderConnectionError, match="unreachable"):
            _drive_coro(offline_provider.generate(TextGenerationRequest(prompt="hello")))
        health = _drive_coro(offline_provider.health_check())
    assert health.reachable is False
    assert "internal-secret" not in caplog.text

    def _timeout_err(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out")

    timeout_provider = OllamaProvider.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_timeout_err),
    )
    with pytest.raises(ProviderTimeoutError, match="timed out"):
        _drive_coro(timeout_provider.generate(TextGenerationRequest(prompt="hello")))

    def _missing_model(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model 'missing:3b' not found"})

    missing_provider = OllamaProvider.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_missing_model),
    )
    with pytest.raises(ProviderModelNotFoundError):
        _drive_coro(
            missing_provider.generate(TextGenerationRequest(model="missing:3b", prompt="hello"))
        )

    def _bad_json(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>not-json</html>")

    bad_json_provider = OllamaProvider.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_bad_json),
    )
    with pytest.raises(ProviderResponseError, match="non-JSON"):
        _drive_coro(bad_json_provider.generate(TextGenerationRequest(prompt="hello")))

    def _bad_embed_dims(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2], [0.3]]})

    bad_embed_provider = OllamaProvider.from_settings(
        valid_test_settings,
        transport=httpx.MockTransport(_bad_embed_dims),
    )
    with pytest.raises(ProviderResponseError, match="inconsistent"):
        _drive_coro(bad_embed_provider.embed(EmbeddingRequest(texts=["a", "b"])))
