"""On-premise Ollama HTTP provider implementing text generation and embedding contracts."""

import json
import logging
from typing import Any

import httpx

from app.ai.exceptions import (
    ProviderConnectionError,
    ProviderModelNotFoundError,
    ProviderResponseError,
    ProviderTimeoutError,
)
from app.ai.interfaces import EmbeddingProvider, TextGenerationProvider
from app.ai.schemas import (
    ChatMessage,
    EmbeddingRequest,
    EmbeddingResponse,
    ProviderHealthStatus,
    TextGenerationRequest,
    TextGenerationResponse,
    ToolCall,
)
from app.core.config import Settings

logger = logging.getLogger(__name__)


def _ns_to_ms(nanoseconds: Any) -> float | None:
    if isinstance(nanoseconds, (int, float)) and nanoseconds >= 0:
        return round(float(nanoseconds) / 1_000_000.0, 2)
    return None


def _extract_error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict) and isinstance(payload.get("error"), str):
            return payload["error"].strip()[:200]
    except (ValueError, TypeError):
        return f"HTTP {response.status_code}"
    return f"HTTP {response.status_code}"


class OllamaProvider(TextGenerationProvider, EmbeddingProvider):
    """HTTP client adapter for the local Ollama runtime via `httpx`."""

    def __init__(
        self,
        *,
        base_url: str,
        default_generation_model: str,
        default_embedding_model: str,
        connect_timeout_seconds: float = 5.0,
        request_timeout_seconds: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.strip().rstrip("/")
        self._default_generation_model = default_generation_model.strip()
        self._default_embedding_model = default_embedding_model.strip()
        self._timeout = httpx.Timeout(
            timeout=request_timeout_seconds,
            connect=connect_timeout_seconds,
        )
        self._transport = transport

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> "OllamaProvider":
        """Construct an OllamaProvider configured from validated Pydantic Settings."""
        return cls(
            base_url=settings.OLLAMA_BASE_URL,
            default_generation_model=settings.OLLAMA_GENERATION_MODEL,
            default_embedding_model=settings.OLLAMA_EMBEDDING_MODEL,
            connect_timeout_seconds=settings.OLLAMA_CONNECT_TIMEOUT_SECONDS,
            request_timeout_seconds=settings.OLLAMA_REQUEST_TIMEOUT_SECONDS,
            transport=transport,
        )

    @property
    def provider_name(self) -> str:
        """Return canonical local provider name."""
        return "ollama"

    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._timeout,
            transport=self._transport,
        )

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        target_model: str | None = None,
    ) -> dict[str, Any]:
        try:
            async with self._build_client() as client:
                response = await client.request(method, path, json=json_body)
        except httpx.TimeoutException as exc:
            logger.warning(
                "Local Ollama request timed out.",
                extra={"provider": self.provider_name, "path": path},
            )
            raise ProviderTimeoutError(
                "Local AI provider request timed out.",
                provider=self.provider_name,
            ) from exc
        except httpx.RequestError as exc:
            logger.warning(
                "Failed to connect to local Ollama runtime.",
                extra={"provider": self.provider_name, "error_type": type(exc).__name__},
            )
            raise ProviderConnectionError(
                "Local AI provider is unreachable.",
                provider=self.provider_name,
            ) from exc

        if response.status_code == 404:
            detail = _extract_error_detail(response)
            if "not found" in detail.lower() or target_model is not None:
                raise ProviderModelNotFoundError(
                    f"Requested local model is unavailable ({detail}).",
                    provider=self.provider_name,
                    model=target_model,
                )
            raise ProviderResponseError(
                f"Local AI provider endpoint returned 404 ({detail}).",
                provider=self.provider_name,
            )

        if response.status_code >= 400:
            detail = _extract_error_detail(response)
            if "not found" in detail.lower() and target_model is not None:
                raise ProviderModelNotFoundError(
                    f"Requested local model is unavailable ({detail}).",
                    provider=self.provider_name,
                    model=target_model,
                )
            raise ProviderResponseError(
                f"Local AI provider returned an error response ({detail}).",
                provider=self.provider_name,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderResponseError(
                "Local AI provider returned non-JSON response payload.",
                provider=self.provider_name,
            ) from exc

        if not isinstance(payload, dict):
            raise ProviderResponseError(
                "Local AI provider returned an unexpected payload type.",
                provider=self.provider_name,
            )
        return payload

    def _serialize_messages(self, request: TextGenerationRequest) -> list[dict[str, Any]]:
        serialized: list[dict[str, Any]] = []
        if request.system_prompt:
            serialized.append({"role": "system", "content": request.system_prompt})

        if request.messages:
            for msg in request.messages:
                serialized.append(self._serialize_single_message(msg))
        elif request.prompt is not None:
            serialized.append({"role": "user", "content": request.prompt})

        return serialized

    @staticmethod
    def _serialize_single_message(msg: ChatMessage) -> dict[str, Any]:
        payload: dict[str, Any] = {"role": msg.role, "content": msg.content}
        if msg.tool_name:
            payload["tool_name"] = msg.tool_name
        if msg.tool_calls:
            payload["tool_calls"] = [
                {
                    "function": {
                        "name": call.name,
                        "arguments": call.arguments,
                    }
                }
                for call in msg.tool_calls
            ]
        return payload

    def _parse_tool_calls(self, raw_calls: Any) -> list[ToolCall]:
        if raw_calls is None:
            return []
        if not isinstance(raw_calls, list):
            raise ProviderResponseError(
                "Ollama returned malformed `tool_calls` structure.",
                provider=self.provider_name,
            )

        parsed_calls: list[ToolCall] = []
        for idx, item in enumerate(raw_calls):
            if not isinstance(item, dict):
                raise ProviderResponseError(
                    "Ollama returned non-object item in `tool_calls`.",
                    provider=self.provider_name,
                )
            func_obj = item.get("function")
            if not isinstance(func_obj, dict) or not isinstance(func_obj.get("name"), str):
                raise ProviderResponseError(
                    "Ollama tool call entry is missing `function.name`.",
                    provider=self.provider_name,
                )
            raw_args = func_obj.get("arguments", {})
            if isinstance(raw_args, str):
                try:
                    raw_args = json.loads(raw_args) if raw_args.strip() else {}
                except ValueError as exc:
                    raise ProviderResponseError(
                        "Ollama tool call arguments JSON could not be parsed.",
                        provider=self.provider_name,
                    ) from exc
            if not isinstance(raw_args, dict):
                raise ProviderResponseError(
                    "Ollama tool call arguments must decode to a JSON object.",
                    provider=self.provider_name,
                )
            call_id = item.get("id")
            parsed_calls.append(
                ToolCall(
                    id=str(call_id) if call_id is not None else f"call_{idx}",
                    name=func_obj["name"].strip(),
                    arguments=raw_args,
                )
            )
        return parsed_calls

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResponse:
        """Execute a local chat/completion request against Ollama `/api/chat`."""
        target_model = (request.model or self._default_generation_model).strip()
        options: dict[str, Any] = {"temperature": request.temperature}
        if request.max_tokens is not None:
            options["num_predict"] = request.max_tokens

        body: dict[str, Any] = {
            "model": target_model,
            "messages": self._serialize_messages(request),
            "stream": False,
            "options": options,
        }
        if request.json_schema is not None:
            body["format"] = request.json_schema
        if request.tools:
            body["tools"] = request.tools

        payload = await self._request_json(
            "POST",
            "/api/chat",
            json_body=body,
            target_model=target_model,
        )

        message_obj = payload.get("message")
        if not isinstance(message_obj, dict):
            raise ProviderResponseError(
                "Ollama `/api/chat` response missing valid `message` object.",
                provider=self.provider_name,
            )

        content = message_obj.get("content", "")
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise ProviderResponseError(
                "Ollama `/api/chat` response `message.content` must be a string.",
                provider=self.provider_name,
            )

        tool_calls = self._parse_tool_calls(message_obj.get("tool_calls"))
        resolved_model = str(payload.get("model") or target_model)

        return TextGenerationResponse(
            provider=self.provider_name,
            model=resolved_model,
            content=content,
            tool_calls=tool_calls,
            done_reason=str(payload["done_reason"]) if payload.get("done_reason") else None,
            prompt_eval_count=(
                int(payload["prompt_eval_count"])
                if isinstance(payload.get("prompt_eval_count"), int)
                else None
            ),
            eval_count=(
                int(payload["eval_count"]) if isinstance(payload.get("eval_count"), int) else None
            ),
            total_duration_ms=_ns_to_ms(payload.get("total_duration")),
        )

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        """Generate dense embedding vectors using Ollama `/api/embed`."""
        target_model = (request.model or self._default_embedding_model).strip()
        payload = await self._request_json(
            "POST",
            "/api/embed",
            json_body={"model": target_model, "input": request.texts},
            target_model=target_model,
        )

        raw_embeddings = payload.get("embeddings")
        if not isinstance(raw_embeddings, list) or len(raw_embeddings) != len(request.texts):
            raise ProviderResponseError(
                "Ollama `/api/embed` response missing expected `embeddings` list.",
                provider=self.provider_name,
            )

        vectors: list[list[float]] = []
        expected_dim: int | None = None
        for vector in raw_embeddings:
            if not isinstance(vector, list) or not vector:
                raise ProviderResponseError(
                    "Ollama `/api/embed` returned an empty or invalid vector.",
                    provider=self.provider_name,
                )
            try:
                float_vec = [float(val) for val in vector]
            except (TypeError, ValueError) as exc:
                raise ProviderResponseError(
                    "Ollama `/api/embed` returned non-numeric vector elements.",
                    provider=self.provider_name,
                ) from exc
            if expected_dim is None:
                expected_dim = len(float_vec)
            elif len(float_vec) != expected_dim:
                raise ProviderResponseError(
                    "Ollama `/api/embed` returned inconsistent vector dimensions.",
                    provider=self.provider_name,
                )
            vectors.append(float_vec)

        if expected_dim is None:
            raise ProviderResponseError(
                "Ollama `/api/embed` returned zero embedding dimensions.",
                provider=self.provider_name,
            )
        return EmbeddingResponse(
            provider=self.provider_name,
            model=str(payload.get("model") or target_model),
            embeddings=vectors,
            dimensions=expected_dim,
            total_duration_ms=_ns_to_ms(payload.get("total_duration")),
        )

    async def list_models(self) -> list[str]:
        """List locally installed Ollama models via `/api/tags`."""
        payload = await self._request_json("GET", "/api/tags")
        models = payload.get("models")
        if not isinstance(models, list):
            raise ProviderResponseError(
                "Ollama `/api/tags` response missing `models` list.",
                provider=self.provider_name,
            )
        names: list[str] = []
        for entry in models:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                names.append(entry["name"])
        return sorted(names)

    async def health_check(self) -> ProviderHealthStatus:
        """Probe local Ollama `/api/tags` without raising on expected offline errors."""
        try:
            installed = await self.list_models()
        except (ProviderConnectionError, ProviderTimeoutError, ProviderResponseError) as exc:
            return ProviderHealthStatus(
                provider=self.provider_name,
                reachable=False,
                installed_models=[],
                detail=str(exc),
            )
        return ProviderHealthStatus(
            provider=self.provider_name,
            reachable=True,
            installed_models=installed,
            detail=f"Local Ollama reachable with {len(installed)} installed model(s).",
        )
