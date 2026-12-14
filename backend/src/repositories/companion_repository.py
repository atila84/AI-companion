"""Persistence for personas and companions."""

from uuid import UUID

from sqlalchemy import select

from src.models.companion import CompanionRecord, PersonaRecord
from src.repositories.base import SQLAlchemyRepository
from src.repositories.orm import CompanionRow, PersonaRow


class PersonaRepository(SQLAlchemyRepository[PersonaRow, PersonaRecord]):
    """Starter and custom personas."""

    model = PersonaRow
    schema = PersonaRecord

    async def list_starters(self) -> list[PersonaRecord]:
        """Return the personas shipped with the app, in a stable order."""
        result = await self._session.execute(
            select(PersonaRow).where(PersonaRow.user_id.is_(None)).order_by(PersonaRow.name)
        )
        return [self._to_schema(row) for row in result.scalars().all()]

    async def list_for_user(self, user_id: UUID) -> list[PersonaRecord]:
        """Return a user's own (custom) personas, oldest first."""
        result = await self._session.execute(
            select(PersonaRow).where(PersonaRow.user_id == user_id).order_by(PersonaRow.created_at, PersonaRow.id)
        )
        return [self._to_schema(row) for row in result.scalars().all()]

    async def update(self, persona_id: UUID, **changes: object) -> PersonaRecord:
        """Apply column changes to one persona.

        Raises:
            LookupError: No persona has that id.
        """
        row = await self._session.get(PersonaRow, persona_id)
        if row is None:
            raise LookupError(f"No persona with id {persona_id}")
        for column, value in changes.items():
            setattr(row, column, value)
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_schema(row)

    async def get_by_share_token(self, token: str) -> PersonaRecord | None:
        """Find the persona shared under a link token (S5.2), or `None`."""
        result = await self._session.execute(select(PersonaRow).where(PersonaRow.share_token == token))
        row = result.scalar_one_or_none()
        return self._to_schema(row) if row is not None else None

    async def get_starter_by_slug(self, slug: str) -> PersonaRecord | None:
        """Find a starter persona by its stable slug."""
        result = await self._session.execute(
            select(PersonaRow).where(PersonaRow.slug == slug, PersonaRow.user_id.is_(None))
        )
        row = result.scalar_one_or_none()
        return self._to_schema(row) if row is not None else None


class CompanionRepository(SQLAlchemyRepository[CompanionRow, CompanionRecord]):
    """A user's companions."""

    model = CompanionRow
    schema = CompanionRecord

    async def list_for_user(self, user_id: UUID) -> list[CompanionRecord]:
        """Return a user's companions, oldest first."""
        result = await self._session.execute(
            select(CompanionRow).where(CompanionRow.user_id == user_id).order_by(CompanionRow.created_at, CompanionRow.id)
        )
        return [self._to_schema(row) for row in result.scalars().all()]

    async def update(self, companion_id: UUID, **changes: object) -> CompanionRecord:
        """Apply column changes to one companion.

        Args:
            companion_id: The companion to update.
            **changes: Column names and new values.

        Raises:
            LookupError: No companion has that id.
        """
        row = await self._session.get(CompanionRow, companion_id)
        if row is None:
            raise LookupError(f"No companion with id {companion_id}")
        for column, value in changes.items():
            setattr(row, column, value)
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_schema(row)
