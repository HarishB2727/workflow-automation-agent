"""Liveness, readiness, and metrics."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ...connectors.registry import REGISTRY
from ...db.models import Run, RunStatus
from ..deps import db_session

router = APIRouter(tags=["ops"])


@router.get("/healthz")
async def liveness() -> dict:
    """Process is up. Deliberately does not touch the database.

    A liveness probe that checks the database restarts every pod when the
    database blips, which is the opposite of what you want.
    """
    return {"status": "ok"}


@router.get("/readyz")
async def readiness(session: AsyncSession = Depends(db_session)) -> dict:
    await session.execute(text("SELECT 1"))
    return {
        "status": "ready",
        "connectors": {
            name: "simulated" if c.simulated else "live"
            for name, c in REGISTRY.items()
        },
    }


@router.get("/stats")
async def stats(session: AsyncSession = Depends(db_session)) -> dict:
    result = await session.execute(
        select(Run.status, func.count(Run.id)).group_by(Run.status)
    )
    counts = {status.value: n for status, n in result.all()}
    total = sum(counts.values())
    completed = counts.get(RunStatus.SUCCEEDED.value, 0)
    return {
        "runs_by_status": counts,
        "total_runs": total,
        # Reported as a plain ratio of what has actually run. No target is
        # baked in anywhere -- this is a measurement, not a claim.
        "completion_rate": round(completed / total, 4) if total else None,
    }


@router.get("/metrics")
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
