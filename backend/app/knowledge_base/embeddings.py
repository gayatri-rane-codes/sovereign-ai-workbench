"""Local Ollama embedding generation and strict 768-dim validation for KB chunks."""

import math
from dataclasses import dataclass

from app.ai import AIProviderError, AITaskType, ModelRouter
from app.ai.router import model_tag_matches
from app.models.knowledge_base import EMBEDDING_DIMENSION


class DocumentEmbeddingError(RuntimeError):
    """Sanitized failure raised when local embedding generation or validation fails."""

    def __init__(self, detail: str, *, error_code: str = "DOCUMENT_EMBEDDING_FAILED") -> None:
        self.detail = detail
        self.error_code = error_code
        super().__init__(detail)


@dataclass(frozen=True)
class ValidatedChunkEmbeddings:
    """Validated local dense embedding vectors guaranteed finite and dimension-checked."""

    provider: str
    model: str
    dimensions: int
    vectors: tuple[list[float], ...]


def validate_embedding_vector(
    vector: object,
    *,
    expected_dimension: int = EMBEDDING_DIMENSION,
) -> list[float]:
    """Validate that one vector is numeric, finite (no NaN/Inf), and exact expected dimension."""
    if not isinstance(vector, list) or len(vector) != expected_dimension:
        actual = len(vector) if isinstance(vector, list) else type(vector).__name__
        raise DocumentEmbeddingError(
            f"Embedding vector dimension mismatch (expected {expected_dimension}, got {actual}).",
            error_code="EMBEDDING_DIMENSION_MISMATCH",
        )

    validated: list[float] = []
    for element in vector:
        if isinstance(element, bool) or not isinstance(element, (int, float)):
            raise DocumentEmbeddingError(
                "Embedding vector contains non-numeric element values.",
                error_code="INVALID_EMBEDDING_VALUE",
            )
        val = float(element)
        if not math.isfinite(val):
            raise DocumentEmbeddingError(
                "Embedding vector contains non-finite values (NaN or Infinity).",
                error_code="INVALID_EMBEDDING_VALUE",
            )
        validated.append(val)
    return validated


async def generate_validated_chunk_embeddings(
    texts: list[str],
    *,
    model_router: ModelRouter,
    batch_size: int = 32,
    expected_dimension: int = EMBEDDING_DIMENSION,
) -> ValidatedChunkEmbeddings:
    """Generate and validate local Ollama embeddings for document chunks without fallback."""
    if not texts:
        raise DocumentEmbeddingError(
            "Cannot generate embeddings for an empty chunk list.",
            error_code="EMPTY_EMBEDDING_INPUT",
        )
    if batch_size < 1 or batch_size > 256:
        raise DocumentEmbeddingError(
            "Embedding batch size must be between 1 and 256.",
            error_code="INVALID_EMBEDDING_BATCH_SIZE",
        )

    try:
        provider, route = model_router.get_embedding_provider(AITaskType.EMBEDDING)
        health = await provider.health_check()
    except AIProviderError as exc:
        raise DocumentEmbeddingError(str(exc), error_code=exc.error_code) from exc

    if not health.reachable:
        raise DocumentEmbeddingError(
            "Local Ollama embedding service is unreachable.",
            error_code="AI_PROVIDER_UNREACHABLE",
        )

    if not model_tag_matches(route.model_name, health.installed_models):
        raise DocumentEmbeddingError(
            f"Configured local embedding model '{route.model_name}' is not installed in Ollama.",
            error_code="AI_MODEL_NOT_FOUND",
        )

    all_vectors: list[list[float]] = []
    resolved_provider = route.provider_name
    resolved_model = route.model_name

    for offset in range(0, len(texts), batch_size):
        batch = texts[offset : offset + batch_size]
        try:
            response = await model_router.embed(
                batch,
                model=route.model_name,
                task=AITaskType.EMBEDDING,
            )
        except AIProviderError as exc:
            raise DocumentEmbeddingError(str(exc), error_code=exc.error_code) from exc

        if response.dimensions != expected_dimension or len(response.embeddings) != len(batch):
            raise DocumentEmbeddingError(
                "Local embedding provider returned an unexpected vector count or dimension.",
                error_code="EMBEDDING_RESPONSE_MISMATCH",
            )

        resolved_provider = response.provider
        resolved_model = response.model
        for raw_vec in response.embeddings:
            all_vectors.append(
                validate_embedding_vector(raw_vec, expected_dimension=expected_dimension)
            )

    return ValidatedChunkEmbeddings(
        provider=resolved_provider,
        model=resolved_model,
        dimensions=expected_dimension,
        vectors=tuple(all_vectors),
    )
