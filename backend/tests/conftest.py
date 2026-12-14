"""Suite-wide test configuration."""

import os

#: A fixed, throwaway Fernet key. Set before anything imports `Settings`, so the
#: suite never depends on a developer's real `MESSAGE_ENCRYPTION_KEYS` and never
#: touches it. Not a secret: it protects nothing.
TEST_ENCRYPTION_KEY = "mxy1vbMuSLPlQvFlT1Q1aSV9eHjMOiw0S9o0dXwHn6k="

os.environ.setdefault("MESSAGE_ENCRYPTION_KEYS", TEST_ENCRYPTION_KEY)

#: Extraction calls a model in the background. Off by default so no test can
#: reach a real provider by accident; tests that cover it inject their own fakes.
os.environ.setdefault("MEMORY_EXTRACTION_ENABLED", "false")
os.environ.setdefault("SESSION_SUMMARY_ENABLED", "false")
#: The suite runs against its **own** database, never the dev one: integration tests assert on
#: whole-table counts, and a developer's live data (or a live check left half-cleaned) used to
#: break them. Override with TEST_DATABASE_URL; it is forced into DATABASE_URL, so every test
#: module and the app's own settings see the same database.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion_test")
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
#: A developer's local image/video servers (Draw Things, ComfyUI) must never be reached by the suite: a test that
#: generates for real is slow and spends their machine. Forced empty, which overrides `backend/.env`.
for _local_backend in ("AUTOMATIC1111_BASE_URL", "COMFYUI_BASE_URL"):
    os.environ[_local_backend] = ""
#: Likewise email: a developer's real SMTP settings in `.env` must never make the suite send mail (it signs up
#: hundreds of throwaway users). Tests that need a mailer build their own.
os.environ["EMAIL_BACKEND"] = "console"
#: And the media-intent reader (S8.4) would call the chat model on every message; tests that want it build their own.
os.environ["MEDIA_INTENT_ENABLED"] = "false"


def pytest_sessionstart(session: object) -> None:
    """Create the test database if missing and migrate it to head. Silent when Postgres is down.

    Integration tests skip themselves when no database answers, so a developer without
    Postgres can still run the unit suite.
    """
    import asyncio
    from pathlib import Path

    import asyncpg
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import make_url

    url = make_url(TEST_DATABASE_URL)
    maintenance = dict(
        user=url.username, password=url.password, host=url.host or "localhost", port=url.port or 5432, database="postgres"
    )

    async def ensure_database() -> None:
        connection = await asyncpg.connect(**maintenance)
        try:
            exists = await connection.fetchval("select 1 from pg_database where datname = $1", url.database)
            if not exists:
                await connection.execute(f'create database "{url.database}"')
        finally:
            await connection.close()

    try:
        asyncio.run(ensure_database())
    except (OSError, asyncpg.PostgresError):
        return
    backend = Path(__file__).resolve().parent.parent
    command.upgrade(Config(str(backend / "alembic.ini")), "head")
