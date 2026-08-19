"""Run orchestration.

The whole design turns on one property: a run can stop at an approval gate and
resume later, on a different process, after a deploy. So every transition is
written to Postgres before it takes effect, and `advance()` is safe to call
repeatedly -- it picks up wherever the persisted state left off.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..config import settings
from ..connectors.base import ConnectorError, TransientError
from ..connectors.registry import find_action
from ..db.models import (
    Approval,
    ApprovalDecision,
    AuditEvent,
    Run,
    RunStatus,
    Step,
    StepStatus,
)
from ..llm import LLM
from .executor import ReferenceError, execute_step
from .planner import plan_run
from .policy import ApprovalPolicy

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    """Normalise a stored timestamp to UTC-aware before comparing it.

    SQLite drops tzinfo on DateTime(timezone=True) columns, so a value read
    back is naive while _now() is aware, and comparing them raises TypeError.
    Postgres preserves it, but a row written by older code might not -- so
    normalise rather than assume.
    """
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


class WorkflowRunner:
    def __init__(
        self,
        session: AsyncSession,
        *,
        policy: ApprovalPolicy | None = None,
        llm: LLM | None = None,
    ) -> None:
        self.session = session
        self.policy = policy or ApprovalPolicy()
        self._llm = llm

    @property
    def llm(self) -> LLM:
        if self._llm is None:
            self._llm = LLM()
        return self._llm

    # ------------------------------------------------------------------ audit

    async def _audit(
        self, run_id: str, kind: str, detail: dict, *, step_id: str | None = None,
        actor: str = "agent",
    ) -> None:
        self.session.add(
            AuditEvent(
                run_id=run_id, step_id=step_id, kind=kind, actor=actor, detail=detail
            )
        )

    async def _load(self, run_id: str) -> Run | None:
        result = await self.session.execute(
            select(Run)
            .where(Run.id == run_id)
            .options(selectinload(Run.steps).selectinload(Step.approval))
        )
        return result.scalar_one_or_none()

    # ----------------------------------------------------------------- create

    async def create_run(
        self, goal: str, requested_by: str, context: dict[str, Any] | None = None
    ) -> Run:
        run = Run(goal=goal, requested_by=requested_by, context=context or {})
        self.session.add(run)
        await self.session.flush()
        await self._audit(
            run.id, "run.created", {"goal": goal}, actor=requested_by
        )
        return run

    # ------------------------------------------------------------------- plan

    async def plan(self, run_id: str) -> Run:
        run = await self._load(run_id)
        if run is None:
            raise ValueError(f"no run {run_id}")
        if run.steps:
            return run  # already planned; planning is not idempotent, so refuse

        run.status = RunStatus.PLANNING
        await self.session.flush()

        plan = plan_run(run.goal, run.context, llm=self.llm)

        if plan.is_blocked:
            run.status = RunStatus.FAILED
            run.error = plan.blocked_reason or "; ".join(plan.validation_errors)
            run.completed_at = _now()
            await self._audit(
                run.id,
                "run.plan_rejected",
                {
                    "blocked_reason": plan.blocked_reason,
                    "validation_errors": plan.validation_errors,
                },
            )
            await self.session.flush()
            return run

        # Appended through the relationship, not inserted by foreign key. The
        # Run is already in the session's identity map with steps loaded as
        # empty; a bare session.add(Step(run_id=...)) leaves that collection
        # stale, and the next advance() sees a run with no steps and calls it
        # succeeded without doing anything.
        for planned in plan.steps:
            run.steps.append(
                Step(
                    run_id=run.id,
                    position=planned.position,
                    connector=planned.connector,
                    action=planned.action,
                    params=planned.params,
                    rationale=planned.rationale,
                    risk=int(planned.risk),
                )
            )

        run.status = RunStatus.RUNNING
        await self.session.flush()
        await self._audit(
            run.id,
            "run.planned",
            {
                "n_steps": len(plan.steps),
                "steps": [
                    f"{s.connector}.{s.action} (risk={s.risk})" for s in plan.steps
                ],
            },
        )
        return run

    # ---------------------------------------------------------------- advance

    async def advance(self, run_id: str) -> Run:
        """Run steps until the run finishes or parks at an approval gate.

        Safe to call again at any time: completed steps are skipped, and a step
        already awaiting approval stops the loop rather than re-requesting.
        """
        run = await self._load(run_id)
        if run is None:
            raise ValueError(f"no run {run_id}")
        if run.status.is_terminal:
            return run

        outputs = {
            step.position: step.output
            for step in run.steps
            if step.status is StepStatus.SUCCEEDED and step.output is not None
        }

        for step in sorted(run.steps, key=lambda s: s.position):
            if step.status in {StepStatus.SUCCEEDED, StepStatus.SKIPPED}:
                continue

            # Parked at a gate: check the decision, or stop and wait.
            if step.status is StepStatus.AWAITING_APPROVAL:
                approval = step.approval
                if approval is None or approval.decision is ApprovalDecision.PENDING:
                    if approval and _as_utc(approval.expires_at) <= _now():
                        approval.decision = ApprovalDecision.EXPIRED
                        run.status = RunStatus.EXPIRED
                        run.error = f"approval for step {step.position} expired"
                        run.completed_at = _now()
                        await self._audit(
                            run.id, "approval.expired", {"step": step.position},
                            step_id=step.id,
                        )
                        await self.session.flush()
                    return run

                if approval.decision is ApprovalDecision.DENIED:
                    step.status = StepStatus.SKIPPED
                    step.error = f"denied by {approval.decided_by}: {approval.reason}"
                    # A denied step means the plan's assumptions no longer
                    # hold. Continuing past it would run later steps against
                    # state the reviewer declined to create.
                    run.status = RunStatus.CANCELLED
                    run.error = step.error
                    run.completed_at = _now()
                    await self._audit(
                        run.id,
                        "run.cancelled_by_denial",
                        {"step": step.position, "reason": approval.reason},
                        step_id=step.id,
                        actor=approval.decided_by or "reviewer",
                    )
                    await self.session.flush()
                    return run

                # Approved: fall through and execute.

            elif step.status is StepStatus.PENDING:
                decision = self.policy.evaluate(step.connector, step.action)
                if decision.requires_approval:
                    await self._request_approval(run, step, decision.reason)
                    await self.session.flush()
                    return run

            # ------------------------------------------------------- execute
            step.status = StepStatus.RUNNING
            step.started_at = _now()
            step.attempts += 1
            await self.session.flush()

            try:
                output = await execute_step(
                    step.connector,
                    step.action,
                    step.params,
                    outputs=outputs,
                    idempotency_key=step.idempotency_key,
                )
            except TransientError as exc:
                step.error = str(exc)
                if step.attempts < settings.step_max_attempts:
                    # Leave it pending so the next advance() retries it. The
                    # idempotency key is unchanged, so a call that actually
                    # landed will not be executed twice.
                    step.status = StepStatus.PENDING
                    await self._audit(
                        run.id,
                        "step.transient_failure",
                        {"step": step.position, "attempt": step.attempts, "error": str(exc)},
                        step_id=step.id,
                    )
                    await self.session.flush()
                    return run
                return await self._fail(run, step, f"transient failure, retries exhausted: {exc}")
            except (ReferenceError, ConnectorError) as exc:
                return await self._fail(run, step, str(exc))
            except Exception as exc:  # noqa: BLE001 - an unexpected error must still park the run
                log.exception("step %s failed unexpectedly", step.id)
                return await self._fail(run, step, f"{type(exc).__name__}: {exc}")

            step.status = StepStatus.SUCCEEDED
            step.output = output
            step.error = None
            step.finished_at = _now()
            outputs[step.position] = output
            await self._audit(
                run.id,
                "step.succeeded",
                {"step": step.position, "action": f"{step.connector}.{step.action}"},
                step_id=step.id,
            )
            await self.session.flush()

        run.status = RunStatus.SUCCEEDED
        run.completed_at = _now()
        run.result = {
            "steps_completed": sum(
                1 for s in run.steps if s.status is StepStatus.SUCCEEDED
            ),
            "final_output": outputs.get(max(outputs)) if outputs else None,
        }
        await self._audit(run.id, "run.succeeded", run.result)
        await self.session.flush()
        return run

    async def _fail(self, run: Run, step: Step, error: str) -> Run:
        step.status = StepStatus.FAILED
        step.error = error
        step.finished_at = _now()
        run.status = RunStatus.FAILED
        run.error = f"step {step.position}: {error}"
        run.completed_at = _now()
        await self._audit(
            run.id, "step.failed", {"step": step.position, "error": error},
            step_id=step.id,
        )
        await self.session.flush()
        return run

    async def _request_approval(self, run: Run, step: Step, reason: str) -> None:
        action = find_action(step.connector, step.action)
        # Render the summary from the *resolved* params where possible, so the
        # reviewer sees "email dana@example.com", not "{{step_1.owner}}".
        params = step.params
        outputs = {
            s.position: s.output
            for s in run.steps
            if s.status is StepStatus.SUCCEEDED and s.output is not None
        }
        try:
            from .executor import resolve

            params = resolve(step.params, outputs)
        except ReferenceError:
            pass  # unresolved is still informative; show the template

        summary = action.summary(params) if action else f"{step.connector}.{step.action}"

        step.status = StepStatus.AWAITING_APPROVAL
        # Assigned through the relationship for the same reason as above: the
        # very next advance() reads step.approval to decide whether to wait.
        step.approval = Approval(
            step_id=step.id,
            run_id=run.id,
            summary=summary,
            expires_at=_now() + timedelta(seconds=settings.approval_ttl_seconds),
        )
        run.status = RunStatus.AWAITING_APPROVAL
        await self._audit(
            run.id,
            "approval.requested",
            {"step": step.position, "reason": reason, "summary": summary},
            step_id=step.id,
        )

    # --------------------------------------------------------------- decide

    async def decide(
        self, approval_id: str, *, approved: bool, decided_by: str, reason: str = ""
    ) -> Approval:
        approval = await self.session.get(Approval, approval_id)
        if approval is None:
            raise ValueError(f"no approval {approval_id}")
        if approval.decision is not ApprovalDecision.PENDING:
            raise ValueError(
                f"approval {approval_id} was already {approval.decision.value}"
            )
        if _as_utc(approval.expires_at) <= _now():
            approval.decision = ApprovalDecision.EXPIRED
            await self.session.flush()
            raise ValueError(f"approval {approval_id} expired")

        approval.decision = (
            ApprovalDecision.APPROVED if approved else ApprovalDecision.DENIED
        )
        approval.decided_by = decided_by
        approval.reason = reason
        approval.decided_at = _now()

        await self._audit(
            approval.run_id,
            "approval.decided",
            {"approved": approved, "reason": reason},
            step_id=approval.step_id,
            actor=decided_by,
        )
        await self.session.flush()
        return approval

    async def cancel(self, run_id: str, *, by: str, reason: str = "") -> Run:
        run = await self._load(run_id)
        if run is None:
            raise ValueError(f"no run {run_id}")
        if run.status.is_terminal:
            return run
        run.status = RunStatus.CANCELLED
        run.error = reason or "cancelled"
        run.completed_at = _now()
        await self._audit(run.id, "run.cancelled", {"reason": reason}, actor=by)
        await self.session.flush()
        return run
