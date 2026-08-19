"""Async engine and session factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from ..config import settings
from .models import Base

_engine = None
_factory: async_sessionmaker[AsyncSession] | None = None


def engine():
    global _engine
    if _engine is None:
        kwargs: dict = {"echo": False}
        # SQLite uses StaticPool and rejects these outright. Postgres is the
        # production target, but the eval harness and local dev run on SQLite,
        # so the pooling config has to be conditional rather than assumed.
        if not settings.database_url.startswith("sqlite"):
            kwargs.update(
                pool_pre_ping=True,  # a worker parked overnight has stale conns
                pool_size=10,
                max_overflow=20,
            )
        _engine = create_async_engine(settings.database_url, **kwargs)
    return _engine


def session_factory() -> async_sessionmaker[AsyncSession]:
    global _factory
    if _factory is None:
        _factory = async_sessionmaker(engine(), expire_on_commit=False)
    return _factory


@asynccontextmanager
async def get_session() -> AsyncIterator[AsyncSession]:
    async with session_factory()() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_models() -> None:
    """Create tables. Fine for dev and tests; production uses Alembic."""
    async with engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
