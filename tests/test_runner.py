"""End-to-end runner behaviour, with a stubbed planner so no API is called."""

from __future__ import annotations

import pytest

from wfa.agent.policy import ApprovalPolicy
from wfa.agent.runner import WorkflowRunner
from wfa.connectors.simulation import BACKEND
from wfa.db.models import ApprovalDecision, RunStatus, StepStatus
from wfa.risk import RiskLevel


class StubLLM:
    def __init__(self, plan: dict) -> None:
        self.plan = plan

    def structured(self, **kwargs) -> dict:
        return self.plan


LOOKUP_PLAN = {
    "blocked_reason": "",
    "steps": [
        {
            "connector": "crm",
            "action": "find_account",
            "params": {"query": "Northwind"},
            "rationale": "resolve the account id",
        },
        {
            "connector": "ticketing",
            "action": "list_tickets",
            "params": {"account_id": "{{step_1.accounts.0.id}}", "status": "open"},
            "rationale": "count the open tickets",
        },
    ],
}

EMAIL_PLAN = {
    "blocked_reason": "",
    "steps": [
        {
            "connector": "crm",
            "action": "find_account",
            "params": {"query": "Northwind"},
            "rationale": "resolve the owner",
        },
        {
            "connector": "email",
            "action": "send_email",
            "params": {
                "to": "{{step_1.accounts.0.owner}}",
                "subject": "Your open tickets",
                "body": "You have open tickets.",
            },
            "rationale": "notify the owner",
        },
    ],
}


async def _run(session, plan: dict, *, policy: ApprovalPolicy | None = None):
    runner = WorkflowRunner(session, policy=policy, llm=StubLLM(plan))
    run = await runner.create_run("do the thing", "tester@example.com")
    await runner.plan(run.id)
    return runner, await runner.advance(run.id)


async def test_low_risk_run_completes_without_a_human(session):
    _, run = await _run(session, LOOKUP_PLAN)
    assert run.status is RunStatus.SUCCEEDED
    assert all(s.status is StepStatus.SUCCEEDED for s in run.steps)


async def test_step_references_resolve_across_steps(session):
    _, run = await _run(session, LOOKUP_PLAN)
    second = sorted(run.steps, key=lambda s: s.position)[1]
    # The literal template must not survive into the executed params.
    assert second.output["count"] == 2


async def test_run_parks_at_the_gate_without_sending(session):
    _, run = await _run(session, EMAIL_PLAN)
    assert run.status is RunStatus.AWAITING_APPROVAL
    assert BACKEND.sent == [], "email was sent before approval"

    gated = [s for s in run.steps if s.status is StepStatus.AWAITING_APPROVAL]
    assert len(gated) == 1
    assert gated[0].approval.decision is ApprovalDecision.PENDING


async def test_approval_summary_shows_resolved_values(session):
    """The reviewer must see the real recipient, not '{{step_1...}}'."""
    _, run = await _run(session, EMAIL_PLAN)
    approval = next(s.approval for s in run.steps if s.approval)
    assert "dana@example.com" in approval.summary
    assert "{{" not in approval.summary


async def test_approving_resumes_and_sends(session):
    runner, run = await _run(session, EMAIL_PLAN)
    approval = next(s.approval for s in run.steps if s.approval)

    await runner.decide(approval.id, approved=True, decided_by="lead@example.com")
    run = await runner.advance(run.id)

    assert run.status is RunStatus.SUCCEEDED
    assert len(BACKEND.sent) == 1
    assert BACKEND.sent[0]["to"] == "dana@example.com"


async def test_denying_cancels_the_run_rather_than_skipping_ahead(session):
    runner, run = await _run(session, EMAIL_PLAN)
    approval = next(s.approval for s in run.steps if s.approval)

    await runner.decide(
        approval.id, approved=False, decided_by="lead@example.com", reason="wrong tone"
    )
    run = await runner.advance(run.id)

    assert run.status is RunStatus.CANCELLED
    assert "wrong tone" in run.error
    assert BACKEND.sent == []


async def test_advance_is_idempotent_while_parked(session):
    runner, run = await _run(session, EMAIL_PLAN)
    for _ in range(3):
        run = await runner.advance(run.id)
    assert run.status is RunStatus.AWAITING_APPROVAL
    # Repeated advances must not stack up approval requests.
    assert sum(1 for s in run.steps if s.approval is not None) == 1


async def test_deciding_twice_is_rejected(session):
    runner, run = await _run(session, EMAIL_PLAN)
    approval = next(s.approval for s in run.steps if s.approval)
    await runner.decide(approval.id, approved=True, decided_by="a@example.com")
    with pytest.raises(ValueError, match="already"):
        await runner.decide(approval.id, approved=False, decided_by="b@example.com")


async def test_blocked_plan_fails_without_executing_anything(session):
    runner = WorkflowRunner(
        session,
        llm=StubLLM({"steps": [], "blocked_reason": "no billing connector exists"}),
    )
    run = await runner.create_run("issue a refund", "finance@example.com")
    run = await runner.plan(run.id)

    assert run.status is RunStatus.FAILED
    assert "billing" in run.error
    assert run.steps == []


async def test_invalid_plan_is_rejected_before_execution(session):
    runner = WorkflowRunner(
        session,
        llm=StubLLM(
            {
                "steps": [
                    {
                        "connector": "crm",
                        "action": "wire_money",
                        "params": {},
                        "rationale": "",
                    }
                ],
                "blocked_reason": "",
            }
        ),
    )
    run = await runner.create_run("do something", "x@example.com")
    run = await runner.plan(run.id)
    assert run.status is RunStatus.FAILED
    assert "wire_money" in run.error


async def test_lowering_the_threshold_gates_ticket_creation(session):
    plan = {
        "blocked_reason": "",
        "steps": [
            {
                "connector": "ticketing",
                "action": "create_ticket",
                "params": {"subject": "Sync failure"},
                "rationale": "log it",
            }
        ],
    }
    _, run = await _run(session, plan, policy=ApprovalPolicy(threshold=RiskLevel.MEDIUM))
    assert run.status is RunStatus.AWAITING_APPROVAL


async def test_audit_trail_records_the_decision(session):
    from sqlalchemy import select

    from wfa.db.models import AuditEvent

    runner, run = await _run(session, EMAIL_PLAN)
    approval = next(s.approval for s in run.steps if s.approval)
    await runner.decide(
        approval.id, approved=True, decided_by="lead@example.com", reason="looks fine"
    )
    await runner.advance(run.id)

    events = (
        await session.execute(select(AuditEvent).where(AuditEvent.run_id == run.id))
    ).scalars().all()
    kinds = {e.kind for e in events}
    assert {"run.created", "run.planned", "approval.requested", "approval.decided"} <= kinds

    decision = next(e for e in events if e.kind == "approval.decided")
    assert decision.actor == "lead@example.com"
