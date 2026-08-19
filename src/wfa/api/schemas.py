"""Request and response models for the HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class CreateRunRequest(BaseModel):
    goal: str = Field(min_length=3, max_length=4000)
    requested_by: str = Field(min_length=1, max_length=255)
    context: dict[str, Any] = Field(default_factory=dict)
    # Plan and start immediately. Set false to inspect the plan before running.
    autostart: bool = True


class StepOut(BaseModel):
    id: str
    position: int
    connector: str
    action: str
    params: dict[str, Any]
    rationale: str
    risk: int
    status: str
    attempts: int
    output: dict[str, Any] | None = None
    error: str | None = None


class ApprovalOut(BaseModel):
    id: str
    run_id: str
    step_id: str
    summary: str
    decision: str
    requested_at: datetime
    expires_at: datetime
    decided_by: str | None = None
    reason: str | None = None


class RunOut(BaseModel):
    id: str
    goal: str
    requested_by: str
    status: str
    context: dict[str, Any]
    result: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime
    completed_at: datetime | None = None
    steps: list[StepOut] = Field(default_factory=list)
    pending_approval: ApprovalOut | None = None


class DecisionRequest(BaseModel):
    approved: bool
    decided_by: str = Field(min_length=1, max_length=255)
    reason: str = ""


class CancelRequest(BaseModel):
    by: str = Field(min_length=1, max_length=255)
    reason: str = ""


class AuditEventOut(BaseModel):
    id: str
    kind: str
    actor: str
    step_id: str | None
    detail: dict[str, Any]
    created_at: datetime
