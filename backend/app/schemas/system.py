"""Pydantic v2 contracts for system health, local model routing, and sovereignty status."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class ProviderStatusSummary(BaseModel):
    """Sanitized status of a configured local AI runtime provider."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    reachable: bool
    installed_models: list[str]
    detail: str


class TaskRouteStatus(BaseModel):
    """Configured task-to-model mapping and local availability."""

    model_config = ConfigDict(extra="forbid")

    task: str
    provider: str
    configured_model: str
    available: bool


class SystemHealthResponse(BaseModel):
    """Authenticated system-wide operational health across API, PostgreSQL, and Ollama."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "degraded"]
    backend_status: Literal["ok"] = "ok"
    database_status: Literal["connected", "unreachable"]
    ai_provider_reachable: bool
    generation_model: str
    generation_model_available: bool
    embedding_model: str
    embedding_model_available: bool
    local_inference_only: Literal[True] = True
    multimodal_active: Literal[False] = False
    ocr_active: Literal[False] = False
    providers: list[ProviderStatusSummary]
    task_routes: list[TaskRouteStatus]


class SovereigntyStatusResponse(BaseModel):
    """Truthful runtime security, local inference, and read-only boundary status."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["enforced_local", "degraded_local_provider_unavailable"]
    on_premise_inference: Literal[True] = True
    inference_mode: Literal["LOCAL_ON_PREMISE"] = "LOCAL_ON_PREMISE"
    external_ai_providers_disabled: Literal[True] = True
    external_api_egress_permitted: Literal[False] = False
    read_only_advisory: Literal[True] = True
    actuator_control_enabled: Literal[False] = False
    llm_direct_db_access: Literal[False] = False
    shell_execution_enabled: Literal[False] = False
    agent_max_iterations: int
    local_provider_name: str
    local_ai_provider_available: bool
    local_models_installed_count: int
    air_gapped_verified: Literal[False] = False
    banner_on_premise: str = "ON-PREMISE INFERENCE"
    banner_read_only: str = "READ-ONLY ADVISORY — NO ACTUATOR CONTROL"
