"""Trusted Python ToolExecutor enforcing RBAC, machine locking, timeouts, and audits."""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.registry import ToolHandlerOutput, ToolRegistry
from app.agent.schemas import (
    ToolExecutionResult,
    ToolExecutionStatus,
    is_valid_machine_id_format,
)
from app.agent.security import sanitize_untrusted_text
from app.agent.tools import AssetNotFoundError, create_default_tool_registry
from app.ai import ModelRouter
from app.core.config import Settings
from app.core.rbac import Capability, get_authorized_machine_ids, has_capability
from app.knowledge_base.embeddings import DocumentEmbeddingError
from app.knowledge_base.retrieval import KnowledgeBaseSearchValidationError
from app.knowledge_base.service import DocumentAuthorizationError
from app.models.asset import Asset
from app.models.enums import UserRole
from app.models.user import User, UserMachineScope
from app.services.audit_service import record_audit_event

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolExecutionContext:
    """Trusted server-side execution context bound outside LLM control."""

    db: Session
    current_user: User | None = None
    target_machine_id: str | None = None
    session_id: uuid.UUID | None = None
    timeout_seconds: float | None = None
    commit_audit: bool = True
    model_router: ModelRouter | None = None
    settings: Settings | None = None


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


def _user_has_machine_scope(db: Session, user: User, target_machine_id: str) -> bool:
    """Check user machine access using preloaded scopes and SQL fallback when applicable."""
    if user.role == UserRole.ADMIN.value:
        return True
    if target_machine_id in set(get_authorized_machine_ids(user)):
        return True
    if isinstance(db, Session):
        stmt = (
            select(UserMachineScope.id)
            .join(Asset, Asset.id == UserMachineScope.asset_id)
            .where(
                UserMachineScope.user_id == user.id,
                Asset.asset_id == target_machine_id,
            )
            .limit(1)
        )
        return db.scalar(stmt) is not None
    return False


def _audit_tool_event(
    context: ToolExecutionContext,
    *,
    action: str,
    resource_type: str,
    resource_id: str,
    outcome: str,
    metadata: dict[str, Any],
) -> None:
    actor_id = context.current_user.id if context.current_user is not None else None
    enriched = dict(metadata)
    if context.session_id is not None:
        enriched.setdefault("session_id", str(context.session_id))
    record_audit_event(
        context.db,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        user_id=actor_id,
        outcome=outcome,
        metadata=enriched,
        commit=context.commit_audit,
    )


class ToolExecutor:
    """Executes only allowlisted, RBAC-authorized, machine-locked, read-only tools."""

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
        """Enforce RBAC, target machine locking, schema checks, timeouts, and auditing."""
        started = time.perf_counter()
        current_user = context.current_user
        safe_tool_name = sanitize_untrusted_text(tool_name, max_length=128).cleaned_text

        # 1. Fail closed unless an active authenticated user with diagnostic permission is bound.
        if (
            current_user is None
            or not getattr(current_user, "is_active", False)
            or not has_capability(current_user.role, Capability.RUN_AGENTIC_DIAGNOSTICS)
        ):
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTION_DENIED",
                resource_type="agent_tool",
                resource_id=safe_tool_name,
                outcome="DENIED",
                metadata={
                    "reason": "missing_or_unauthorized_user_context",
                    "target_machine_id": context.target_machine_id,
                },
            )
            return ToolExecutionResult(
                tool_name=safe_tool_name,
                status=ToolExecutionStatus.REJECTED,
                data=None,
                error="Authenticated active user with diagnostic permission is required.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )

        # 2. Validate bound target_machine_id and verify user machine isolation outside LLM control.
        raw_target = context.target_machine_id or ""
        locked_machine_id = raw_target.strip()
        if not locked_machine_id or not is_valid_machine_id_format(locked_machine_id):
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTION_DENIED",
                resource_type="agent_tool",
                resource_id=safe_tool_name,
                outcome="DENIED",
                metadata={
                    "reason": "missing_or_invalid_target_machine_id",
                    "user_role": current_user.role,
                },
            )
            return ToolExecutionResult(
                tool_name=safe_tool_name,
                status=ToolExecutionStatus.REJECTED,
                data=None,
                error="A valid server-bound target machine identifier is required.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )

        if not _user_has_machine_scope(context.db, current_user, locked_machine_id):
            _audit_tool_event(
                context,
                action="AGENT_TOOL_MACHINE_DENIED",
                resource_type="asset",
                resource_id=locked_machine_id,
                outcome="DENIED",
                metadata={
                    "tool_name": safe_tool_name,
                    "user_role": current_user.role,
                    "reason": "user_lacks_target_machine_scope",
                },
            )
            return ToolExecutionResult(
                tool_name=safe_tool_name,
                status=ToolExecutionStatus.REJECTED,
                data=None,
                error="Authenticated user is not authorized to access the target machine.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )

        # 3. Allowlist lookup and per-tool RBAC capability verification.
        definition = self._registry.get(tool_name)
        if definition is None:
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTION_DENIED",
                resource_type="agent_tool",
                resource_id=safe_tool_name,
                outcome="DENIED",
                metadata={
                    "reason": "tool_not_allowlisted",
                    "user_role": current_user.role,
                    "target_machine_id": locked_machine_id,
                },
            )
            return ToolExecutionResult(
                tool_name=safe_tool_name,
                status=ToolExecutionStatus.REJECTED,
                data=None,
                error="Tool is not registered in the read-only allowlist.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )

        if not has_capability(current_user.role, definition.required_capability):
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTION_DENIED",
                resource_type="agent_tool",
                resource_id=definition.name,
                outcome="DENIED",
                metadata={
                    "reason": "insufficient_tool_capability",
                    "required_capability": definition.required_capability.value,
                    "user_role": current_user.role,
                    "target_machine_id": locked_machine_id,
                },
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.REJECTED,
                data=None,
                error="Insufficient role permissions to execute the requested tool.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )

        # 4. Validate payload shape and enforce server-locked machine_id against LLM overrides.
        raw_args = {} if arguments is None else arguments
        if not isinstance(raw_args, dict):
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTED",
                resource_type="agent_tool",
                resource_id=definition.name,
                outcome=ToolExecutionStatus.VALIDATION_ERROR.value,
                metadata={
                    "reason": "arguments_not_object",
                    "target_machine_id": locked_machine_id,
                },
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.VALIDATION_ERROR,
                data=None,
                error="Tool arguments must be provided as a JSON object.",
                execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                is_simulated=None,
                data_origin=None,
            )

        effective_args = dict(raw_args)
        if "machine_id" in effective_args and effective_args["machine_id"] is not None:
            raw_supplied_mid = str(effective_args["machine_id"]).strip()
            if (
                is_valid_machine_id_format(raw_supplied_mid)
                and raw_supplied_mid != locked_machine_id
            ):
                _audit_tool_event(
                    context,
                    action="AGENT_TOOL_MACHINE_OVERRIDE_BLOCKED",
                    resource_type="asset",
                    resource_id=raw_supplied_mid,
                    outcome="DENIED",
                    metadata={
                        "tool_name": definition.name,
                        "bound_target_machine_id": locked_machine_id,
                        "attempted_machine_id": raw_supplied_mid,
                        "user_role": current_user.role,
                    },
                )
                return ToolExecutionResult(
                    tool_name=definition.name,
                    status=ToolExecutionStatus.REJECTED,
                    data=None,
                    error="Tool arguments cannot override the bound target machine.",
                    execution_time_ms=round((time.perf_counter() - started) * 1000.0, 2),
                    is_simulated=None,
                    data_origin=None,
                )
        else:
            if "machine_id" in definition.args_schema.model_fields:
                effective_args["machine_id"] = locked_machine_id

        try:
            validated_args = definition.args_schema.model_validate(effective_args)
        except ValidationError as exc:
            # Strip raw invalid inputs to avoid reflecting sensitive content into tool results.
            summary = "; ".join(
                f"{'.'.join(str(p) for p in err.get('loc', ())) or 'input'}: {err.get('msg')}"
                for err in exc.errors()
            )
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTED",
                resource_type="agent_tool",
                resource_id=definition.name,
                outcome=ToolExecutionStatus.VALIDATION_ERROR.value,
                metadata={
                    "target_machine_id": locked_machine_id,
                    "user_role": current_user.role,
                    "error_category": "VALIDATION_ERROR",
                },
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

        # 5. Execute read-only handler safely and record immutable AuditLog outcome.
        try:
            handler_coro = (
                definition.handler(context, validated_args)
                if definition.accepts_context
                else definition.handler(context.db, validated_args)
            )
            output = await _run_with_optional_event_loop_timeout(
                handler_coro,
                timeout_seconds=effective_timeout,
            )
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTED",
                resource_type="agent_tool",
                resource_id=definition.name,
                outcome=output.status.value,
                metadata={
                    "target_machine_id": locked_machine_id,
                    "user_role": current_user.role,
                    "required_capability": definition.required_capability.value,
                    "duration_ms": duration_ms,
                },
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=output.status,
                data=output.data,
                error=None,
                execution_time_ms=duration_ms,
                is_simulated=output.is_simulated,
                data_origin=output.data_origin,
            )
        except DocumentAuthorizationError:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTION_DENIED",
                resource_type="agent_tool",
                resource_id=definition.name,
                outcome="DENIED",
                metadata={
                    "reason": "document_authorization_denied",
                    "target_machine_id": locked_machine_id,
                    "user_role": current_user.role,
                    "duration_ms": duration_ms,
                },
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.REJECTED,
                data=None,
                error="Access to requested Knowledge Base scope is denied.",
                execution_time_ms=duration_ms,
                is_simulated=None,
                data_origin=None,
            )
        except KnowledgeBaseSearchValidationError as exc:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTED",
                resource_type="agent_tool",
                resource_id=definition.name,
                outcome=ToolExecutionStatus.VALIDATION_ERROR.value,
                metadata={
                    "target_machine_id": locked_machine_id,
                    "user_role": current_user.role,
                    "error_category": "VALIDATION_ERROR",
                    "duration_ms": duration_ms,
                },
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.VALIDATION_ERROR,
                data=None,
                error=str(exc),
                execution_time_ms=duration_ms,
                is_simulated=None,
                data_origin=None,
            )
        except DocumentEmbeddingError as exc:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTED",
                resource_type="agent_tool",
                resource_id=definition.name,
                outcome=ToolExecutionStatus.ERROR.value,
                metadata={
                    "target_machine_id": locked_machine_id,
                    "user_role": current_user.role,
                    "error_category": exc.error_code,
                    "duration_ms": duration_ms,
                },
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.ERROR,
                data=None,
                error="Local Knowledge Base embedding retrieval service is unavailable.",
                execution_time_ms=duration_ms,
                is_simulated=None,
                data_origin=None,
            )
        except AssetNotFoundError:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTED",
                resource_type="agent_tool",
                resource_id=definition.name,
                outcome=ToolExecutionStatus.NOT_FOUND.value,
                metadata={
                    "target_machine_id": locked_machine_id,
                    "user_role": current_user.role,
                    "duration_ms": duration_ms,
                },
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.NOT_FOUND,
                data=None,
                error="Requested industrial asset was not found.",
                execution_time_ms=duration_ms,
                is_simulated=None,
                data_origin=None,
            )
        except TimeoutError:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            logger.warning(
                "Diagnostic tool execution timed out.",
                extra={"tool_name": definition.name, "timeout_seconds": effective_timeout},
            )
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTED",
                resource_type="agent_tool",
                resource_id=definition.name,
                outcome=ToolExecutionStatus.TIMEOUT.value,
                metadata={
                    "target_machine_id": locked_machine_id,
                    "user_role": current_user.role,
                    "duration_ms": duration_ms,
                },
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.TIMEOUT,
                data=None,
                error="Tool execution exceeded the configured timeout limit.",
                execution_time_ms=duration_ms,
                is_simulated=None,
                data_origin=None,
            )
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            logger.error(
                "Diagnostic tool execution failed safely.",
                extra={"tool_name": definition.name, "error_type": type(exc).__name__},
            )
            if hasattr(context.db, "rollback"):
                try:
                    context.db.rollback()
                except Exception as rollback_exc:
                    logger.warning(
                        "Failed to reset session before writing tool error audit.",
                        extra={"error_type": type(rollback_exc).__name__},
                    )
            _audit_tool_event(
                context,
                action="AGENT_TOOL_EXECUTED",
                resource_type="agent_tool",
                resource_id=definition.name,
                outcome=ToolExecutionStatus.ERROR.value,
                metadata={
                    "target_machine_id": locked_machine_id,
                    "user_role": current_user.role,
                    "error_type": type(exc).__name__,
                    "duration_ms": duration_ms,
                },
            )
            return ToolExecutionResult(
                tool_name=definition.name,
                status=ToolExecutionStatus.ERROR,
                data=None,
                error="Tool execution failed due to an internal data retrieval error.",
                execution_time_ms=duration_ms,
                is_simulated=None,
                data_origin=None,
            )
