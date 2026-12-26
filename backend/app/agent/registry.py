"""Strict allowlisted read-only diagnostic tool registry."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agent.schemas import ToolExecutionStatus
from app.core.rbac import Capability

APPROVED_READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "get_machine_status",
        "get_latest_sensor_data",
        "get_sensor_history",
        "get_active_alerts",
        "get_machine_events",
        "get_error_logs",
        "get_maintenance_history",
        "get_machine_health",
        "search_knowledge_base",
    }
)


@dataclass(frozen=True)
class ToolHandlerOutput:
    """Normalized internal payload returned by a registered diagnostic tool handler."""

    data: dict[str, Any]
    status: ToolExecutionStatus = ToolExecutionStatus.SUCCESS
    is_simulated: bool | None = True
    data_origin: str | None = "SIMULATED"


ToolHandler = Callable[[Session, Any], Awaitable[ToolHandlerOutput]]


class ToolNotAllowedError(KeyError):
    """Raised when attempting to access or register a non-allowlisted tool."""


@dataclass(frozen=True)
class ToolDefinition:
    """Immutable metadata and handler binding for a single allowlisted read-only tool."""

    name: str
    description: str
    args_schema: type[BaseModel]
    handler: ToolHandler
    read_only: bool = True
    required_capability: Capability = Capability.RUN_AGENTIC_DIAGNOSTICS

    def to_ollama_function(self) -> dict[str, Any]:
        """Export tool specification in Ollama/OpenAI JSON Schema function format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.args_schema.model_json_schema(),
            },
        }


class ToolRegistry:
    """Registry holding strictly allowlisted, unique, read-only diagnostic tools."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, definition: ToolDefinition) -> None:
        """Register an approved read-only tool cleanly without duplicates."""
        if definition.name not in APPROVED_READ_ONLY_TOOLS:
            raise ToolNotAllowedError(
                f"Tool '{definition.name}' is not in the approved read-only allowlist."
            )
        if not definition.read_only:
            raise ValueError(f"Tool '{definition.name}' must be marked read_only=True.")
        if definition.name in self._tools:
            raise ValueError(f"Duplicate registration rejected for tool '{definition.name}'.")
        self._tools[definition.name] = definition

    def get(self, tool_name: str) -> ToolDefinition | None:
        """Look up an explicitly registered tool by name (returns None if not allowlisted)."""
        if tool_name not in APPROVED_READ_ONLY_TOOLS:
            return None
        return self._tools.get(tool_name)

    def require(self, tool_name: str) -> ToolDefinition:
        """Return a registered ToolDefinition or raise ToolNotAllowedError."""
        definition = self.get(tool_name)
        if definition is None:
            raise ToolNotAllowedError(f"Tool '{tool_name}' is not registered in the allowlist.")
        return definition

    def list_tools(self) -> list[ToolDefinition]:
        """Return all registered tools in deterministic sorted name order."""
        return [self._tools[name] for name in sorted(self._tools)]

    def list_names(self) -> list[str]:
        """Return sorted registered tool names."""
        return sorted(self._tools)

    def to_ollama_tools(self) -> list[dict[str, Any]]:
        """Serialize registered tools into Ollama `/api/chat` tool specifications."""
        return [tool.to_ollama_function() for tool in self.list_tools()]
