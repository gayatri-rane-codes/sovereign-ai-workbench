"""Genuine live integration tests against the local Ollama service (no mocks)."""

import asyncio

import pytest

from app.ai import (
    EmbeddingRequest,
    OllamaProvider,
    ProviderModelNotFoundError,
    TextGenerationRequest,
)
from app.ai.evaluation import evaluate_adr010_modes
from app.core.config import Settings


@pytest.mark.ollama
def test_live_ollama_generation_embeddings_and_adr010_evaluation() -> None:
    """Verify real local Ollama connectivity, qwen2.5:3b, nomic-embed-text, and ADR-010 modes."""
    settings = Settings()
    provider = OllamaProvider.from_settings(settings)

    async def _run() -> dict[str, object]:
        health = await provider.health_check()
        assert health.reachable is True
        assert any(m.startswith("qwen2.5:3b") for m in health.installed_models)
        assert any(m.startswith("nomic-embed-text") for m in health.installed_models)

        gen = await provider.generate(
            TextGenerationRequest(
                model=settings.OLLAMA_GENERATION_MODEL,
                system_prompt="Reply in one short sentence.",
                prompt="Confirm readiness for local industrial telemetry diagnostics.",
                temperature=0.0,
                max_tokens=48,
            )
        )
        assert gen.provider == "ollama"
        assert gen.content.strip() != ""

        emb = await provider.embed(
            EmbeddingRequest(
                model=settings.OLLAMA_EMBEDDING_MODEL,
                texts=["CNC-001 spindle bearing overheating above 90 degrees C"],
            )
        )
        assert len(emb.embeddings) == 1
        assert emb.dimensions == 768

        with pytest.raises(ProviderModelNotFoundError):
            await provider.generate(
                TextGenerationRequest(
                    model="nonexistent-local-model-999:latest",
                    prompt="Hello",
                )
            )

        adr010 = await evaluate_adr010_modes(
            provider,
            model=settings.OLLAMA_GENERATION_MODEL,
        )
        return {"adr010": adr010, "embed_dim": emb.dimensions}

    result = asyncio.run(_run())
    adr010 = result["adr010"]
    assert isinstance(adr010, dict)
    assert adr010["total_cases"] == 4
    assert adr010["structured_json_output"]["schema_valid_count"] == 4
