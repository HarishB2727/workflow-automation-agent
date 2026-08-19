"""FastAPI application."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pythonjsonlogger import json as jsonlogger

from ..config import settings
from ..db.session import init_models
from .routes import approvals, health, runs


def _configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(
        jsonlogger.JsonFormatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _configure_logging()
    log = logging.getLogger(__name__)
    # Convenient in dev and CI. In production Alembic owns the schema and this
    # is a no-op against an already-migrated database.
    await init_models()
    log.info(
        "started",
        extra={"model": settings.model, "threshold": str(settings.approval_threshold)},
    )
    yield


app = FastAPI(
    title="Workflow Automation Agent",
    version="0.1.0",
    description=(
        "Plans multi-step workflows across enterprise APIs and executes them, "
        "pausing at approval checkpoints for anything irreversible."
    ),
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(runs.router)
app.include_router(approvals.router)


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.get("/", tags=["ops"])
async def root() -> dict:
    return {
        "service": "workflow-automation-agent",
        "docs": "/docs",
        "approval_threshold": str(settings.approval_threshold),
    }
