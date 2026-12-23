"""Provider-agnostic Pydantic v2 request/response contracts for local AI providers."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ToolCall(BaseModel):
    """Structured tool invocation requested by an LLM."""

    model_config = ConfigDict(extra="forbid")

    id: str | None = None
    name: str = Field(..., min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)


class ChatMessage(BaseModel):
    """Normalized chat message exchanged with a local text generation provider."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    tool_calls: list[ToolCall] | None = None
    tool_name: str | None = None


class TextGenerationRequest(BaseModel):
    """Provider-agnostic request for local text generation, chat, or tool calling."""

    model_config = ConfigDict(extra="forbid")

    prompt: str | None = None
    messages: list[ChatMessage] | None = None
    model: str | None = None
    system_prompt: str | None = None
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=32768)
    json_schema: dict[str, Any] | Literal["json"] | None = None
    tools: list[dict[str, Any]] | None = None

    @model_validator(mode="after")
    def validate_prompt_or_messages(self) -> "TextGenerationRequest":
        """Require either a non-empty prompt or at least one chat message."""
        has_prompt = self.prompt is not None and bool(self.prompt.strip())
        has_messages = bool(self.messages)
        if not has_prompt and not has_messages:
            raise ValueError("TextGenerationRequest requires either `prompt` or `messages`.")
        return self


class TextGenerationResponse(BaseModel):
    """Normalized response returned by a TextGenerationProvider."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    model: str
    content: str
    tool_calls: list[ToolCall] = Field(default_factory=list)
    done_reason: str | None = None
    prompt_eval_count: int | None = None
    eval_count: int | None = None
    total_duration_ms: float | None = None


class EmbeddingRequest(BaseModel):
    """Provider-agnostic request for dense vector embeddings."""

    model_config = ConfigDict(extra="forbid")

    texts: list[str] = Field(..., min_length=1, max_length=256)
    model: str | None = None

    @field_validator("texts")
    @classmethod
    def validate_texts_non_empty(cls, values: list[str]) -> list[str]:
        """Ensure every submitted input string contains non-whitespace content."""
        cleaned = [item for item in values if item and item.strip()]
        if len(cleaned) != len(values):
            raise ValueError("All embedding input texts must be non-empty.")
        return values


class EmbeddingResponse(BaseModel):
    """Normalized dense vector embedding response."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    model: str
    embeddings: list[list[float]]
    dimensions: int = Field(..., ge=1)
    total_duration_ms: float | None = None


class ProviderHealthStatus(BaseModel):
    """Truthful connectivity and model availability report for a local AI provider."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    reachable: bool
    installed_models: list[str] = Field(default_factory=list)
    detail: str
