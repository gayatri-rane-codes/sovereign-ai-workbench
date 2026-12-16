"""Health check response schemas."""

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Application liveness payload (explicitly does not assert database health)."""

    status: Literal["ok"] = "ok"
    service: str
    environment: str
    on_premise_inference: Literal[True] = True
    read_only_advisory: Literal[True] = True
    database_checked: Literal[False] = False
    message: str


class DatabaseHealthResponse(BaseModel):
    """Database readiness payload reflecting a live connectivity check."""

    status: Literal["ok", "unavailable"]
    database: Literal["connected", "unreachable"]
    detail: str
