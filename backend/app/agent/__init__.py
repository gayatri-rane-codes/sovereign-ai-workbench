"""Controlled agent read-only diagnostic tool registry and execution framework."""

from app.agent.executor import ToolExecutionContext, ToolExecutor
from app.agent.registry import (
    APPROVED_READ_ONLY_TOOLS,
    ToolDefinition,
    ToolHandlerOutput,
    ToolNotAllowedError,
    ToolRegistry,
)
from app.agent.schemas import (
    GetActiveAlertsInput,
    GetErrorLogsInput,
    GetLatestSensorDataInput,
    GetMachineEventsInput,
    GetMachineHealthInput,
    GetMachineStatusInput,
    GetMaintenanceHistoryInput,
    GetSensorHistoryInput,
    SearchKnowledgeBaseInput,
    ToolExecutionResult,
    ToolExecutionStatus,
)
from app.agent.tools import AssetNotFoundError, create_default_tool_registry

__all__ = [
    "APPROVED_READ_ONLY_TOOLS",
    "AssetNotFoundError",
    "GetActiveAlertsInput",
    "GetErrorLogsInput",
    "GetLatestSensorDataInput",
    "GetMachineEventsInput",
    "GetMachineHealthInput",
    "GetMachineStatusInput",
    "GetMaintenanceHistoryInput",
    "GetSensorHistoryInput",
    "SearchKnowledgeBaseInput",
    "ToolDefinition",
    "ToolExecutionContext",
    "ToolExecutionResult",
    "ToolExecutionStatus",
    "ToolExecutor",
    "ToolHandlerOutput",
    "ToolNotAllowedError",
    "ToolRegistry",
    "create_default_tool_registry",
]
