"""Shared integration fixtures."""

import os
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings
from src.db import build_engine

LOCAL_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """A session whose every write is rolled back when the test ends."""
    settings = Settings(_env_file=None, anthropic_api_key="x", database_url=LOCAL_URL)  # type: ignore[call-arg]
    engine = build_engine(settings)
    try:
        connection = await engine.connect()
    except OSError:
        await engine.dispose()
        pytest.skip(f"no Postgres at {LOCAL_URL}")

    try:
        has_table = (await connection.execute(text("SELECT to_regclass('public.users')"))).scalar()
        await connection.rollback()  # end the autobegun transaction before opening our own
        if not has_table:
            pytest.skip("users table missing: run `alembic upgrade head`")

        outer = await connection.begin()
        # create_savepoint: the service's commit() releases a savepoint, not `outer`.
        session = AsyncSession(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
        try:
            yield session
        finally:
            await session.close()
            await outer.rollback()
    finally:
        await connection.close()
        await engine.dispose()
