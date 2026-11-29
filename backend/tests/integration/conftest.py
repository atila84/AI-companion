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


class _AlwaysVerified:
    """A stand-in age gate for tests that are about something else than the gate."""

    async def is_verified(self, user_id: object) -> bool:
        return True


def verify_everyone(app: object) -> None:
    """Make every user a verified adult for the rest of the test (the gate itself is tested in
    `test_age_verification.py`). The caller's fixture is expected to clear `dependency_overrides`."""
    from src.api.deps import get_age_verification_service

    app.dependency_overrides[get_age_verification_service] = lambda: _AlwaysVerified()  # type: ignore[attr-defined]
