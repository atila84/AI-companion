"""Round-trip tests for `SQLAlchemyRepository` against real Postgres (S1.1.3).

The fixture table is defined on its **own** declarative base, not `src.db.Base`.
Putting it on the application base would make Alembic's autogenerate see it and
try to create a test table in every migration.

Skipped when no database is reachable, so the suite still passes without one.
"""

import os
from collections.abc import AsyncIterator

import pytest
from pydantic import BaseModel, ConfigDict
from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from src.config import Settings
from src.db import NAMING_CONVENTION, build_engine, check_connection
from src.repositories import Repository, SQLAlchemyRepository

LOCAL_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")


class FixtureBase(DeclarativeBase):
    """Separate from the app's Base so Alembic never sees these tables."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class WidgetRow(FixtureBase):
    __tablename__ = "test_widgets"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(unique=True)


class Widget(BaseModel):
    """Pydantic counterpart — what the repository hands back."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class WidgetRepository(SQLAlchemyRepository[WidgetRow, Widget]):
    """A new entity costs exactly this much."""

    model = WidgetRow
    schema = Widget


def _settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None, anthropic_api_key="sk-ant-test", database_url=LOCAL_URL
    )


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """Create the fixture table, yield a session, then drop it."""
    engine = build_engine(_settings())
    reachable, _ = await check_connection(engine)
    if not reachable:
        await engine.dispose()
        pytest.skip(f"no Postgres at {LOCAL_URL}")

    async with engine.begin() as conn:
        await conn.run_sync(FixtureBase.metadata.drop_all)
        await conn.run_sync(FixtureBase.metadata.create_all)

    factory = async_sessionmaker(bind=engine, expire_on_commit=False, class_=AsyncSession)
    try:
        async with factory() as db_session:
            yield db_session
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(FixtureBase.metadata.drop_all)
        await engine.dispose()


async def test_add_returns_the_persisted_row(session: AsyncSession) -> None:
    repo = WidgetRepository(session)

    widget = await repo.add(name="first")

    assert widget.name == "first"
    assert widget.id is not None, "server-generated key should be populated"


async def test_add_returns_pydantic_not_orm(session: AsyncSession) -> None:
    """The whole point of the seam: an ORM instance would stay session-bound and
    lazy-load later, leaking the database layer past the repository."""
    widget = await WidgetRepository(session).add(name="inert")

    assert isinstance(widget, Widget)
    assert not isinstance(widget, WidgetRow)


async def test_get_round_trips(session: AsyncSession) -> None:
    repo = WidgetRepository(session)
    created = await repo.add(name="round-trip")

    fetched = await repo.get(created.id)

    assert fetched == created


async def test_get_returns_none_for_a_missing_row(session: AsyncSession) -> None:
    assert await WidgetRepository(session).get(999_999) is None


async def test_list_returns_rows(session: AsyncSession) -> None:
    repo = WidgetRepository(session)
    for name in ("a", "b", "c"):
        await repo.add(name=name)

    rows = await repo.list()

    assert [w.name for w in rows] == ["a", "b", "c"]


async def test_list_respects_limit_and_offset(session: AsyncSession) -> None:
    repo = WidgetRepository(session)
    for name in ("a", "b", "c"):
        await repo.add(name=name)

    assert [w.name for w in await repo.list(limit=2)] == ["a", "b"]
    assert [w.name for w in await repo.list(limit=2, offset=1)] == ["b", "c"]


async def test_delete_reports_whether_it_removed_anything(session: AsyncSession) -> None:
    """Callers need to tell "gone now" from "was never there"."""
    repo = WidgetRepository(session)
    created = await repo.add(name="doomed")

    assert await repo.delete(created.id) is True
    assert await repo.delete(created.id) is False
    assert await repo.get(created.id) is None


async def test_add_does_not_commit(session: AsyncSession) -> None:
    """The caller owns the transaction. If `add` committed, a service could not
    write to two repositories atomically."""
    repo = WidgetRepository(session)
    created = await repo.add(name="rolled-back")

    await session.rollback()

    assert await repo.get(created.id) is None


async def test_repository_satisfies_the_protocol(session: AsyncSession) -> None:
    """Structural check: services depend on the protocol, not the base class."""
    repo: Repository[Widget] = WidgetRepository(session)

    assert await repo.list() == []
