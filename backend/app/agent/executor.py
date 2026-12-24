"""Trusted Python ToolExecutor enforcing allowlist validation, timeouts, and safe errors."""

import asyncio
import logging
import time
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agent.registry import ToolHandlerOutput, ToolRegistry
from app.agent.schemas import ToolExecutionResult, ToolExecutionStatus
from app.agent.tools import AssetNotFoundError, create_default_tool_registry
from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolExecutionContext:
    """Trusted server-side execution context passed into tool handlers."""

    db: Session
    timeout_seconds: float | None = None


async def _run_with_optional_event_loop_timeout(
    coro: Awaitable[ToolHandlerOutput],
    timeout_seconds: float,
) -> ToolHandlerOutput:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # Runs cleanly inside socket-free synchronous coroutine drivers when no loop exists.
        return await coro
    return await asyncio.wait_for(coro, timeout=timeout_seconds)


class ToolExecutor:
    """Executes only explicitly allowlisted, schema-validated, read-only diagnostic tools."""

    def __init__(
        self,
        *,
        registry: ToolRegistry | None = None,
        default_timeout_seconds: float = 15.0,
    ) -> None:
        self._registry = registry if registry is not None else create_default_tool_registry()
        self._default_timeout_seconds = max(float(default_timeout_seconds), 0.01)

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        registry: ToolRegistry | None = None,
    ) -> "ToolExecutor":
        """Build a ToolExecutor configured from validated application settings."""
        return cls(
            registry=registry,
            default_timeout_seconds=float(settings.AGENT_TOOL_TIMEOUT_SECONDS),
        )

    @property
    def registry(self) -> ToolRegistry:
        """Return underlying allowlisted ToolRegistry."""
        return self._registry

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None,
        context: ToolExecutionContext,
    ) -> ToolExecutionResult:
        """Validate tool allowance and arguments, enforce timeout, and sanitize output."""
        started = time.perf_counter()

        definition = self._registry.get(tool_name)
        if definition is None:
            return ToolExecutionResult(
                tool_name=tool_name,
                status=ToolExecutionStatus.REJECTED,
                data=None,
                error="Tool is not registered in the read-only allowlist.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )

        raw_args = {} if arguments is None else arguments
        if not isinstance(raw_args, dict):
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.VALIDATION_ERROR,
                data=None,
                error="Tool arguments must be provided as a JSON object.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )

        try:
            validated_args = definition.args_schema.model_validate(raw_args)
        except ValidationError as exc:
            # Strip raw invalid inputs to avoid reflecting sensitive content into tool results.
            summary = "; ".join(
                f"{'.'.join(str(p) for p in err.get('loc', ())) or 'input'}: {err.get('msg')}"
                for err in exc.errors()
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.VALIDATION_ERROR,
                data=None,
                error=summary[:300] or "Invalid tool arguments.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )

        effective_timeout = (
            context.timeout_seconds
            if context.timeout_seconds is not None and context.timeout_seconds > 0
            else self._default_timeout_seconds
        )

        try:
            output = await _run_with_optional_event_loop_timeout(
                definition.handler(context.db, validated_args),
                timeout_seconds=effective_timeout,
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=output.status,
                data=output.data,
                error=None,
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=output.is_simulated,
                data_origin=output.data_origin,
            )
        except AssetNotFoundError:
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.NOT_FOUND,
                data=None,
                error="Requested industrial asset was not found.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )
        except TimeoutError:
            logger.warning(
                "Diagnostic tool execution timed out.",
                extra={"tool_name": definition.name, "timeout_seconds": effective_timeout},
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.TIMEOUT,
                data=None,
                error="Tool execution exceeded the configured timeout limit.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )
        except Exception as exc:
            logger.error(
                "Diagnostic tool execution failed safely.",
                extra={"tool_name": definition.name, "error_type": type(exc).__name__},
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.ERROR,
                data=None,
                error="Tool execution failed due to an internal data retrieval error.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )
