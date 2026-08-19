"""ORM -> response-model conversion."""

from __future__ import annotations

from ..db.models import Approval, ApprovalDecision, Run, Step, StepStatus
from .schemas import ApprovalOut, RunOut, StepOut


def step_out(step: Step) -> StepOut:
    return StepOut(
        id=step.id,
        position=step.position,
        connector=step.connector,
        action=step.action,
        params=step.params,
        rationale=step.rationale,
        risk=step.risk,
        status=step.status.value,
        attempts=step.attempts,
        output=step.output,
        error=step.error,
    )


def approval_out(approval: Approval) -> ApprovalOut:
    return ApprovalOut(
        id=approval.id,
        run_id=approval.run_id,
        step_id=approval.step_id,
        summary=approval.summary,
        decision=approval.decision.value,
        requested_at=approval.requested_at,
        expires_at=approval.expires_at,
        decided_by=approval.decided_by,
        reason=approval.reason,
    )


def run_out(run: Run) -> RunOut:
    pending = None
    for step in run.steps:
        if (
            step.status is StepStatus.AWAITING_APPROVAL
            and step.approval is not None
            and step.approval.decision is ApprovalDecision.PENDING
        ):
            pending = approval_out(step.approval)
            break

    return RunOut(
        id=run.id,
        goal=run.goal,
        requested_by=run.requested_by,
        status=run.status.value,
        context=run.context,
        result=run.result,
        error=run.error,
        created_at=run.created_at,
        completed_at=run.completed_at,
        steps=[step_out(s) for s in sorted(run.steps, key=lambda s: s.position)],
        pending_approval=pending,
    )
