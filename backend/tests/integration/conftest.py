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


async def confirm_email(app: object, email: str) -> None:
    """Mark an account's address as verified, as if the person had followed the emailed link (the link flow itself
    is tested in `test_email_verification.py`). Uses the app's overridden session so it sees the test's data."""
    from sqlalchemy import text

    from src.db import get_session

    async for session in app.dependency_overrides[get_session]():  # type: ignore[attr-defined]
        await session.execute(text("update users set email_verified_at = clock_timestamp() where email = :e"), {"e": email.lower()})


class InMemoryCrisisLog:
    """Collects crisis events instead of writing them, so a test that happens to send a crisis message
    neither touches the database through the app's global engine nor leaks rows into other tests."""

    def __init__(self) -> None:
        self.events: list = []

    async def record(self, event: object) -> None:
        self.events.append(event)


@pytest.fixture(autouse=True)
def quiet_crisis_log() -> "InMemoryCrisisLog":
    """Every integration test gets an in-memory crisis log unless it overrides `get_crisis_event_log` itself."""
    import os

    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.api.deps import get_crisis_event_log
    from src.main import app

    log = InMemoryCrisisLog()
    app.dependency_overrides[get_crisis_event_log] = lambda: log
    yield log
    app.dependency_overrides.pop(get_crisis_event_log, None)


class InMemoryUsageLog:
    """Collects usage events instead of writing them (same reason as `InMemoryCrisisLog`)."""

    def __init__(self) -> None:
        self.events: list = []

    async def record(self, event: object) -> None:
        self.events.append(event)


@pytest.fixture(autouse=True)
def quiet_usage_meter() -> "InMemoryUsageLog":
    """Every integration test meters into memory unless it overrides `get_usage_meter` itself."""
    import os

    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.api.deps import get_settings, get_usage_meter
    from src.main import app
    from src.services.usage.meter import UsageMeter
    from src.services.usage.pricing import UsagePricing

    log = InMemoryUsageLog()
    app.dependency_overrides[get_usage_meter] = lambda: UsageMeter(UsagePricing(get_settings()), log)
    yield log
    app.dependency_overrides.pop(get_usage_meter, None)


@pytest.fixture
async def intimate_starter(db_session: AsyncSession) -> str:
    """A starter whose default mode is intimate, for this test only; returns its slug.

    None ships since S8.15 (four companionship/roleplay starters), but the rules still have to hold for one that comes
    back: picking it never enters the 18+ tier by itself, and a companion playing it is gated. Written in the test's own
    transaction, so it is rolled back with everything else (its own connection deadlocked against that transaction).
    """
    await db_session.execute(text(
        "INSERT INTO personas (id, slug, name, backstory, personality, default_mode) VALUES "
        "(gen_random_uuid(), 'test-intimate', 'Romantic Partner', 'An attentive partner.', 'Affectionate.', 'intimate')"
    ))
    await db_session.flush()
    return "test-intimate"
