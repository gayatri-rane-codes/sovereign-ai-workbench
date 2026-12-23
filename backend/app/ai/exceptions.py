"""Domain exceptions for on-premise AI model providers."""


class AIProviderError(Exception):
    """Base error raised by local AI model providers without exposing internal secrets."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        error_code: str = "AI_PROVIDER_ERROR",
    ) -> None:
        self.provider = provider
        self.error_code = error_code
        super().__init__(message)


class ProviderConnectionError(AIProviderError):
    """Raised when the local AI runtime is unreachable or drops the connection."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            error_code="AI_PROVIDER_UNREACHABLE",
        )


class ProviderTimeoutError(AIProviderError):
    """Raised when a local AI request exceeds configured connection or read timeouts."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            error_code="AI_PROVIDER_TIMEOUT",
        )


class ProviderModelNotFoundError(AIProviderError):
    """Raised when the requested local model is not available on the runtime."""

    def __init__(self, message: str, *, provider: str, model: str | None = None) -> None:
        self.model = model
        super().__init__(
            message,
            provider=provider,
            error_code="AI_MODEL_NOT_FOUND",
        )


class ProviderResponseError(AIProviderError):
    """Raised when the AI runtime returns an invalid status code or malformed payload."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            error_code="AI_PROVIDER_BAD_RESPONSE",
        )


class ProviderCapabilityNotImplementedError(AIProviderError, NotImplementedError):
    """Raised when an unimplemented extension capability (e.g. vision/OCR) is called."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            error_code="AI_CAPABILITY_NOT_IMPLEMENTED",
        )
