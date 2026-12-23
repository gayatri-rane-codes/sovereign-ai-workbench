"""Abstract provider interfaces isolating AI runtimes from application business logic."""

from abc import ABC, abstractmethod
from typing import Any

from app.ai.schemas import (
    EmbeddingRequest,
    EmbeddingResponse,
    ProviderHealthStatus,
    TextGenerationRequest,
    TextGenerationResponse,
)


class TextGenerationProvider(ABC):
    """Abstract interface for locally hosted reasoning, chat, and structured generation."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Return stable identifier for the underlying provider implementation."""

    @abstractmethod
    async def generate(self, request: TextGenerationRequest) -> TextGenerationResponse:
        """Execute a synchronous or chat-formatted generation request."""

    @abstractmethod
    async def list_models(self) -> list[str]:
        """Return model identifiers currently available on the local provider."""

    @abstractmethod
    async def health_check(self) -> ProviderHealthStatus:
        """Check live connectivity and report available models safely."""


class EmbeddingProvider(ABC):
    """Abstract interface for locally hosted dense vector embedding providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Return stable identifier for the underlying provider implementation."""

    @abstractmethod
    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        """Generate dense embedding vectors for one or more text inputs."""

    @abstractmethod
    async def health_check(self) -> ProviderHealthStatus:
        """Check live connectivity and embedding runtime availability safely."""


class MultimodalVisionProvider(ABC):
    """Future extension interface for local multimodal vision models (not yet implemented)."""

    is_implemented: bool = False

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Return stable identifier for future multimodal vision providers."""

    @abstractmethod
    async def analyze_image(self, image_bytes: bytes, prompt: str) -> dict[str, Any]:
        """Analyze an industrial image/diagram locally (unimplemented in Phase 2)."""


class OCRProvider(ABC):
    """Future extension interface for local OCR document extraction (not yet implemented)."""

    is_implemented: bool = False

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Return stable identifier for future local OCR providers."""

    @abstractmethod
    async def extract_text(self, document_bytes: bytes, mime_type: str) -> str:
        """Extract text from scanned images or PDFs locally (unimplemented in Phase 2)."""
