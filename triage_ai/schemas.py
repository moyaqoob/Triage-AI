from typing import Any, Literal

from pydantic import BaseModel, Field


class TicketCreate(BaseModel):
    description: str = Field(min_length=5, max_length=4000)
    affected_service: str = Field(min_length=2, max_length=128)
    idempotency_key: str | None = Field(
        default=None,
        description="Optional client key — duplicate POSTs return the original ticket",
        max_length=128,
    )


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    actor: str = Field(default="oncall", max_length=128)


class TicketSummary(BaseModel):
    ticket_id: str
    status: str
    description: str
    affected_service: str
    created_at: str
    updated_at: str


class TicketResponse(BaseModel):
    ticket_id: str
    status: str
    resolution: str | None = None
    interrupt: dict[str, Any] | None = None
    audit_log: list[dict[str, Any]] = Field(default_factory=list)
    tool_trace: list[dict[str, Any]] = Field(default_factory=list)
    state: dict[str, Any] | None = None
    next: list[str] | None = None


class HealthResponse(BaseModel):
    status: str
    version: str
    env: str
    llm_enabled: bool
    remediation_dry_run: bool
