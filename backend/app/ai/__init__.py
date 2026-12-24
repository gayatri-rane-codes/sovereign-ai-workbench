"""Modular local AI provider abstractions, Ollama implementation, and task router."""

from app.ai.exceptions import (
    AIProviderError,
    ProviderCapabilityNotImplementedError,
    ProviderConnectionError,
    ProviderModelNotFoundError,
    ProviderResponseError,
    ProviderTimeoutError,
)
from app.ai.interfaces import (
    EmbeddingProvider,
    MultimodalVisionProvider,
    OCRProvider,
    TextGenerationProvider,
)
from app.ai.ollama_provider import OllamaProvider
from app.ai.router import AITaskType, ModelRoute, ModelRouter, get_model_router_dep
from app.ai.schemas import (
    ChatMessage,
    EmbeddingRequest,
    EmbeddingResponse,
    ProviderHealthStatus,
    TextGenerationRequest,
    TextGenerationResponse,
    ToolCall,
)

__all__ = [
    "AIProviderError",
    "AITaskType",
    "ChatMessage",
    "EmbeddingProvider",
    "EmbeddingRequest",
    "EmbeddingResponse",
    "ModelRoute",
    "ModelRouter",
    "MultimodalVisionProvider",
    "OCRProvider",
    "OllamaProvider",
    "ProviderCapabilityNotImplementedError",
    "ProviderConnectionError",
    "ProviderHealthStatus",
    "ProviderModelNotFoundError",
    "ProviderResponseError",
    "ProviderTimeoutError",
    "TextGenerationProvider",
    "TextGenerationRequest",
    "TextGenerationResponse",
    "ToolCall",
    "get_model_router_dep",
]
