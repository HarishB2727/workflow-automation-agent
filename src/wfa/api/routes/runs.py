"""Run lifecycle endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ...agent.runner import WorkflowRunner
from ...db.models import AuditEvent, Run, RunStatus, Step
from ...db.session import session_factory
from ..deps import db_session
from ..schemas import AuditEventOut, CancelRequest, CreateRunRequest, RunOut
from ..serializers import run_out

log = logging.getLogger(__name__)
router = APIRouter(prefix="/runs", tags=["runs"])


async def _drive(run_id: str) -> None:
    """Plan and advance a run in the background.

    Uses its own session: the request's session is closed by the time this
    runs. Everything it does is persisted, so a crash here leaves the run
    resumable rather than lost.
    """
    try:
        async with session_factory()() as session:
            runner = WorkflowRunner(session)
            await runner.plan(run_id)
            await runner.advance(run_id)
            await session.commit()
    except Exception:
        log.exception("background run %s failed", run_id)


@router.post("", response_model=RunOut, status_code=201)
async def create_run(
    payload: CreateRunRequest,
    background: BackgroundTasks,
    session: AsyncSession = Depends(db_session),
) -> RunOut:
    runner = WorkflowRunner(session)
    run = await runner.create_run(payload.goal, payload.requested_by, payload.context)
    await session.commit()

    if payload.autostart:
        background.add_task(_drive, run.id)

    refreshed = await session.execute(
        select(Run)
        .where(Run.id == run.id)
        .options(selectinload(Run.steps).selectinload(Step.approval))
    )
    return run_out(refreshed.scalar_one())


@router.get("", response_model=list[RunOut])
async def list_runs(
    status: RunStatus | None = None,
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(db_session),
) -> list[RunOut]:
    query = (
        select(Run)
        .options(selectinload(Run.steps).selectinload(Step.approval))
        .order_by(Run.created_at.desc())
        .limit(limit)
    )
    if status is not None:
        query = query.where(Run.status == status)
    result = await session.execute(query)
    return [run_out(r) for r in result.scalars().all()]


@router.get("/{run_id}", response_model=RunOut)
async def get_run(
    run_id: str, session: AsyncSession = Depends(db_session)
) -> RunOut:
    result = await session.execute(
        select(Run)
        .where(Run.id == run_id)
        .options(selectinload(Run.steps).selectinload(Step.approval))
    )
    run = result.scalar_one_or_none()
    if run is None:
        raise HTTPException(404, f"no run {run_id}")
    return run_out(run)


@router.post("/{run_id}/plan", response_model=RunOut)
async def plan_run(
    run_id: str, session: AsyncSession = Depends(db_session)
) -> RunOut:
    """Plan without executing, so the plan can be reviewed first."""
    runner = WorkflowRunner(session)
    try:
        run = await runner.plan(run_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return run_out(run)


@router.post("/{run_id}/advance", response_model=RunOut)
async def advance_run(
    run_id: str, session: AsyncSession = Depends(db_session)
) -> RunOut:
    """Resume a run. Idempotent -- returns immediately if it is still parked."""
    runner = WorkflowRunner(session)
    try:
        run = await runner.advance(run_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return run_out(run)


@router.post("/{run_id}/cancel", response_model=RunOut)
async def cancel_run(
    run_id: str,
    payload: CancelRequest,
    session: AsyncSession = Depends(db_session),
) -> RunOut:
    runner = WorkflowRunner(session)
    try:
        run = await runner.cancel(run_id, by=payload.by, reason=payload.reason)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return run_out(run)


@router.get("/{run_id}/audit", response_model=list[AuditEventOut])
async def run_audit(
    run_id: str, session: AsyncSession = Depends(db_session)
) -> list[AuditEventOut]:
    result = await session.execute(
        select(AuditEvent)
        .where(AuditEvent.run_id == run_id)
        .order_by(AuditEvent.created_at)
    )
    return [
        AuditEventOut(
            id=e.id,
            kind=e.kind,
            actor=e.actor,
            step_id=e.step_id,
            detail=e.detail,
            created_at=e.created_at,
        )
        for e in result.scalars().all()
    ]
