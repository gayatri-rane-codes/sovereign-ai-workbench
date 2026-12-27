"""Controlled agent read-only diagnostic tool registry and execution framework."""

from app.agent.executor import ToolExecutionContext, ToolExecutor
from app.agent.planner import (
    MAX_ITERATIONS,
    BoundedReActPlanner,
    PlannerExecutionResult,
    SafeTraceRecord,
)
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
from app.agent.security import (
    SanitizationResult,
    sanitize_untrusted_data,
    sanitize_untrusted_text,
    wrap_untrusted_tool_observation,
    wrap_untrusted_user_query,
)
from app.agent.tools import AssetNotFoundError, create_default_tool_registry

__all__ = [
    "APPROVED_READ_ONLY_TOOLS",
    "AssetNotFoundError",
    "BoundedReActPlanner",
    "GetActiveAlertsInput",
    "GetErrorLogsInput",
    "GetLatestSensorDataInput",
    "GetMachineEventsInput",
    "GetMachineHealthInput",
    "GetMachineStatusInput",
    "GetMaintenanceHistoryInput",
    "GetSensorHistoryInput",
    "MAX_ITERATIONS",
    "PlannerExecutionResult",
    "SafeTraceRecord",
    "SanitizationResult",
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
    "sanitize_untrusted_data",
    "sanitize_untrusted_text",
    "wrap_untrusted_tool_observation",
    "wrap_untrusted_user_query",
]
