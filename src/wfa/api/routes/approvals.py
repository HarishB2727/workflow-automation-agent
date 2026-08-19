"""Approval queue: what is waiting on a human, and the decision endpoint."""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...agent.runner import WorkflowRunner
from ...db.models import Approval, ApprovalDecision
from ..deps import db_session
from ..schemas import ApprovalOut, DecisionRequest
from ..serializers import approval_out
from .runs import _drive

log = logging.getLogger(__name__)
router = APIRouter(prefix="/approvals", tags=["approvals"])


@router.get("", response_model=list[ApprovalOut])
async def list_pending(
    session: AsyncSession = Depends(db_session),
) -> list[ApprovalOut]:
    """The reviewer's inbox: everything currently blocking a run."""
    result = await session.execute(
        select(Approval)
        .where(Approval.decision == ApprovalDecision.PENDING)
        .order_by(Approval.requested_at)
    )
    return [approval_out(a) for a in result.scalars().all()]


@router.get("/{approval_id}", response_model=ApprovalOut)
async def get_approval(
    approval_id: str, session: AsyncSession = Depends(db_session)
) -> ApprovalOut:
    approval = await session.get(Approval, approval_id)
    if approval is None:
        raise HTTPException(404, f"no approval {approval_id}")
    return approval_out(approval)


@router.post("/{approval_id}/decide", response_model=ApprovalOut)
async def decide(
    approval_id: str,
    payload: DecisionRequest,
    background: BackgroundTasks,
    session: AsyncSession = Depends(db_session),
) -> ApprovalOut:
    """Approve or deny. On approval the run resumes in the background."""
    runner = WorkflowRunner(session)
    try:
        approval = await runner.decide(
            approval_id,
            approved=payload.approved,
            decided_by=payload.decided_by,
            reason=payload.reason,
        )
    except ValueError as exc:
        # Already-decided and expired are conflicts, not server errors.
        status = 404 if "no approval" in str(exc) else 409
        raise HTTPException(status, str(exc)) from exc

    await session.commit()
    background.add_task(_drive_advance, approval.run_id)
    return approval_out(approval)


async def _drive_advance(run_id: str) -> None:
    """Resume an already-planned run after a decision."""
    from ...db.session import session_factory

    try:
        async with session_factory()() as session:
            await WorkflowRunner(session).advance(run_id)
            await session.commit()
    except Exception:
        log.exception("resuming run %s after approval failed", run_id)
