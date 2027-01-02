"""Task-aware local ModelRouter decoupling domain services from provider instances."""

from dataclasses import dataclass
from enum import StrEnum

import httpx
from fastapi import Request

from app.ai.exceptions import (
    AIProviderError,
    ProviderCapabilityNotImplementedError,
    ProviderModelNotFoundError,
)
from app.ai.interfaces import (
    EmbeddingProvider,
    TextGenerationProvider,
)
from app.ai.ollama_provider import OllamaProvider
from app.ai.schemas import (
    EmbeddingRequest,
    EmbeddingResponse,
    ProviderHealthStatus,
    TextGenerationRequest,
    TextGenerationResponse,
)
from app.core.config import Settings


class AITaskType(StrEnum):
    """Supported and reserved on-premise AI routing tasks."""

    DIAGNOSTIC_REASONING = "diagnostic_reasoning"
    REPORT_SYNTHESIS = "report_synthesis"
    EMBEDDING = "embedding"
    OCR = "ocr"
    IMAGE_UNDERSTANDING = "image_understanding"


@dataclass(frozen=True)
class ModelRoute:
    """Target local provider and model configuration for a task."""

    task: AITaskType
    provider_name: str
    model_name: str
    modality: str


def model_tag_matches(configured_model: str, installed_models: list[str]) -> bool:
    """Return True if configured_model matches an installed tag (handling implicit :latest)."""
    target = configured_model.strip()
    if not target:
        return False
    installed_set = {m.strip() for m in installed_models if m.strip()}
    if target in installed_set:
        return True
    if ":" not in target and f"{target}:latest" in installed_set:
        return True
    return False


class ModelRouter:
    """Routes AI tasks exclusively to registered local on-premise model providers."""

    def __init__(
        self,
        *,
        text_providers: dict[str, TextGenerationProvider],
        embedding_providers: dict[str, EmbeddingProvider],
        routes: dict[AITaskType, ModelRoute],
    ) -> None:
        self._text_providers = dict(text_providers)
        self._embedding_providers = dict(embedding_providers)
        self._routes = dict(routes)

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> "ModelRouter":
        """Build default local ModelRouter wired to OllamaProvider from Settings."""
        ollama = OllamaProvider.from_settings(settings, transport=transport)
        routes: dict[AITaskType, ModelRoute] = {
            AITaskType.DIAGNOSTIC_REASONING: ModelRoute(
                task=AITaskType.DIAGNOSTIC_REASONING,
                provider_name=ollama.provider_name,
                model_name=settings.OLLAMA_GENERATION_MODEL,
                modality="text_generation",
            ),
            AITaskType.REPORT_SYNTHESIS: ModelRoute(
                task=AITaskType.REPORT_SYNTHESIS,
                provider_name=ollama.provider_name,
                model_name=settings.OLLAMA_GENERATION_MODEL,
                modality="text_generation",
            ),
            AITaskType.EMBEDDING: ModelRoute(
                task=AITaskType.EMBEDDING,
                provider_name=ollama.provider_name,
                model_name=settings.OLLAMA_EMBEDDING_MODEL,
                modality="embedding",
            ),
        }
        return cls(
            text_providers={ollama.provider_name: ollama},
            embedding_providers={ollama.provider_name: ollama},
            routes=routes,
        )

    @property
    def configured_routes(self) -> dict[AITaskType, ModelRoute]:
        """Return shallow copy of registered task routes."""
        return dict(self._routes)

    def has_route(self, task: AITaskType) -> bool:
        """Return True if `task` is explicitly registered and locally routable."""
        if task in {AITaskType.OCR, AITaskType.IMAGE_UNDERSTANDING}:
            return False
        return task in self._routes

    def resolve_route(self, task: AITaskType) -> ModelRoute:
        """Resolve configured local route for `task` or fail cleanly."""
        if task in {AITaskType.OCR, AITaskType.IMAGE_UNDERSTANDING}:
            raise ProviderCapabilityNotImplementedError(
                f"Task '{task.value}' requires multimodal/OCR models that are not implemented.",
                provider="unimplemented",
            )
        route = self._routes.get(task)
        if route is None:
            raise AIProviderError(
                f"No local route configured for task '{task.value}'.",
                provider="router",
                error_code="AI_ROUTE_NOT_CONFIGURED",
            )
        return route

    def get_text_provider(self, task: AITaskType) -> tuple[TextGenerationProvider, ModelRoute]:
        """Return the registered TextGenerationProvider and ModelRoute for `task`."""
        route = self.resolve_route(task)
        if route.modality != "text_generation":
            raise AIProviderError(
                f"Task '{task.value}' requires modality '{route.modality}', not text generation.",
                provider=route.provider_name,
                error_code="AI_TASK_MODALITY_MISMATCH",
            )
        provider = self._text_providers.get(route.provider_name)
        if provider is None:
            raise AIProviderError(
                f"Registered text provider '{route.provider_name}' is unavailable.",
                provider=route.provider_name,
                error_code="AI_PROVIDER_NOT_REGISTERED",
            )
        return provider, route

    def get_embedding_provider(
        self,
        task: AITaskType = AITaskType.EMBEDDING,
    ) -> tuple[EmbeddingProvider, ModelRoute]:
        """Return the registered EmbeddingProvider and ModelRoute for embedding tasks."""
        route = self.resolve_route(task)
        if route.modality != "embedding":
            raise AIProviderError(
                f"Task '{task.value}' requires modality '{route.modality}', not embedding.",
                provider=route.provider_name,
                error_code="AI_TASK_MODALITY_MISMATCH",
            )
        provider = self._embedding_providers.get(route.provider_name)
        if provider is None:
            raise AIProviderError(
                f"Registered embedding provider '{route.provider_name}' is unavailable.",
                provider=route.provider_name,
                error_code="AI_PROVIDER_NOT_REGISTERED",
            )
        return provider, route

    async def generate_for_task(
        self,
        task: AITaskType,
        request: TextGenerationRequest,
    ) -> TextGenerationResponse:
        """Route a text-generation request to the local provider/model configured for `task`."""
        provider, route = self.get_text_provider(task)
        effective_model = (request.model or route.model_name).strip()
        if not effective_model:
            raise ProviderModelNotFoundError(
                "No local generation model is configured for this task.",
                provider=route.provider_name,
                model=None,
            )
        scoped_request = request.model_copy(update={"model": effective_model})
        return await provider.generate(scoped_request)

    async def embed(
        self,
        texts: list[str],
        *,
        model: str | None = None,
        task: AITaskType = AITaskType.EMBEDDING,
    ) -> EmbeddingResponse:
        """Route a dense embedding request to the configured local embedding provider."""
        provider, route = self.get_embedding_provider(task)
        effective_model = (model or route.model_name).strip()
        if not effective_model:
            raise ProviderModelNotFoundError(
                "No local embedding model is configured for this task.",
                provider=route.provider_name,
                model=None,
            )
        req = EmbeddingRequest(texts=texts, model=effective_model)
        return await provider.embed(req)

    async def check_health(self) -> tuple[list[ProviderHealthStatus], dict[AITaskType, bool]]:
        """Probe each unique local provider once and check configured model availability."""
        probed: dict[str, ProviderHealthStatus] = {}

        for name, provider in {**self._text_providers, **self._embedding_providers}.items():
            if name not in probed:
                probed[name] = await provider.health_check()

        task_availability: dict[AITaskType, bool] = {}
        for task, route in self._routes.items():
            provider_status = probed.get(route.provider_name)
            if provider_status is None or not provider_status.reachable:
                task_availability[task] = False
            else:
                task_availability[task] = model_tag_matches(
                    route.model_name,
                    provider_status.installed_models,
                )

        statuses = [probed[key] for key in sorted(probed)]
        return statuses, task_availability


async def get_model_router_dep(request: Request) -> ModelRouter:
    """FastAPI dependency returning the app-level local ModelRouter."""
    router: ModelRouter | None = getattr(request.app.state, "model_router", None)
    if router is None:
        raise AIProviderError(
            "Local AI ModelRouter is not initialized.",
            provider="router",
            error_code="AI_ROUTER_NOT_INITIALIZED",
        )
    return router
