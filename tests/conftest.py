from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from wfa.connectors.simulation import BACKEND
from wfa.db.models import Base


@pytest.fixture(autouse=True)
def clean_backend():
    BACKEND.reset()
    yield
    BACKEND.reset()


@pytest_asyncio.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


class StubLLM:
    """Returns a canned plan. Keeps the suite offline and deterministic."""

    def __init__(self, plan: dict):
        self.plan = plan
        self.calls = 0

    def structured(self, **kwargs) -> dict:
        self.calls += 1
        return self.plan


@pytest.fixture
def stub_llm():
    return StubLLM
