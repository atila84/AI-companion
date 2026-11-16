"""The repository seam: the only place that knows SQL.

Services depend on the `Repository` protocol, never on SQLAlchemy. That is the
point of the layer — the same reasoning as the provider seam in
`services/providers/base.py` (`CLAUDE.md`), applied to persistence.

Repositories return **Pydantic models, never ORM instances**. Handing an ORM
object to a service would leak the database layer in a way an import check
cannot catch: the object stays bound to its session, lazy-loads on attribute
access, and raises long after the repository call looks like it succeeded.
Converting at the boundary makes the returned value inert and obviously safe.
"""

from __future__ import annotations

from typing import Any, Generic, Protocol, TypeVar

from pydantic import BaseModel
from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import Base

#: The SQLAlchemy ORM model a repository persists.
ModelT = TypeVar("ModelT", bound=Base)

#: The Pydantic model a repository returns. Covariant: a repository of a
#: subtype is usable where one of the supertype is expected.
SchemaT = TypeVar("SchemaT", bound=BaseModel, covariant=True)


class Repository(Protocol, Generic[SchemaT]):
    """What services may assume about persistence.

    Structural, so a fake in a test satisfies it without inheriting anything.
    """

    async def get(self, entity_id: Any) -> SchemaT | None:
        """Return one row by primary key, or `None` if it does not exist."""
        ...

    async def list(self, *, limit: int = 100, offset: int = 0) -> list[SchemaT]:
        """Return a page of rows."""
        ...

    async def add(self, **values: Any) -> SchemaT:
        """Insert one row and return it as persisted."""
        ...

    async def delete(self, entity_id: Any) -> bool:
        """Delete one row. Returns whether anything was deleted."""
        ...


class SQLAlchemyRepository(Generic[ModelT, SchemaT]):
    """Shared async implementation over one ORM model.

    Subclasses bind the two types and nothing else, so a new entity costs a
    three-line subclass rather than another copy of this logic.

    Transactions are the caller's: methods `flush` so server defaults and
    generated keys are populated, but never `commit`. A service that writes to
    two repositories must be able to do so atomically, which is impossible if
    each call commits itself.
    """

    model: type[ModelT]
    schema: type[SchemaT]

    def __init__(self, session: AsyncSession) -> None:
        """Initialize the repository.

        Args:
            session: The session this repository reads and writes through.
        """
        self._session = session

    def _to_schema(self, instance: ModelT) -> SchemaT:
        """Convert an ORM row to its Pydantic model.

        Args:
            instance: A persisted ORM instance.

        Returns:
            The detached Pydantic representation.
        """
        return self.schema.model_validate(instance, from_attributes=True)

    async def get(self, entity_id: Any) -> SchemaT | None:
        """Return one row by primary key.

        Args:
            entity_id: Primary key value.

        Returns:
            The row, or `None` when no row has that key.
        """
        instance = await self._session.get(self.model, entity_id)
        return self._to_schema(instance) if instance is not None else None

    async def list(self, *, limit: int = 100, offset: int = 0) -> list[SchemaT]:
        """Return a page of rows.

        Always bounded: an unbounded `list()` is fine on a developer's laptop
        and a production incident on a large table.

        Args:
            limit: Maximum rows to return.
            offset: Rows to skip.

        Returns:
            The rows, oldest-first by primary key.
        """
        result = await self._session.execute(
            select(self.model).order_by(*self.model.__table__.primary_key).limit(limit).offset(offset)
        )
        return [self._to_schema(row) for row in result.scalars().all()]

    async def add(self, **values: Any) -> SchemaT:
        """Insert one row.

        Args:
            **values: Column values for the new row.

        Returns:
            The row as persisted, including server-generated values.
        """
        instance = self.model(**values)
        self._session.add(instance)
        # Flush, not commit: the caller owns the transaction boundary.
        await self._session.flush()
        await self._session.refresh(instance)
        return self._to_schema(instance)

    async def delete(self, entity_id: Any) -> bool:
        """Delete one row.

        Args:
            entity_id: Primary key value.

        Returns:
            Whether a row was actually deleted, so a caller can tell "gone now"
            from "was never there".
        """
        result = await self._session.execute(
            sa_delete(self.model).where(self.model.__table__.primary_key.columns[0] == entity_id)
        )
        await self._session.flush()
        return bool(result.rowcount)
