"""Modular local AI provider abstractions and Ollama implementation."""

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
    "ChatMessage",
    "EmbeddingProvider",
    "EmbeddingRequest",
    "EmbeddingResponse",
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
]
