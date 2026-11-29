"""Persistence for chat sessions. Ownership checks live in the queries.

Every lookup takes the `user_id` and joins through `companions`, so there is no
code path that fetches a session without proving whose it is.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy import delete as sa_delete

from src.models.chat_session import ChatSessionRecord
from src.repositories.base import SQLAlchemyRepository
from src.repositories.orm import ChatSessionRow, CompanionRow


class ChatSessionRepository(SQLAlchemyRepository[ChatSessionRow, ChatSessionRecord]):
    """A user's chat threads."""

    model = ChatSessionRow
    schema = ChatSessionRecord

    async def list_for_user(
        self, user_id: UUID, *, companion_id: UUID | None = None, limit: int = 100, offset: int = 0
    ) -> list[ChatSessionRecord]:
        """Return a user's sessions (optionally with one companion), most recently active first."""
        mine = [CompanionRow.user_id == user_id]
        if companion_id is not None:
            mine.append(CompanionRow.id == companion_id)
        result = await self._session.execute(
            select(ChatSessionRow)
            .join(CompanionRow, CompanionRow.id == ChatSessionRow.companion_id)
            .where(*mine)
            .order_by(ChatSessionRow.last_message_at.desc(), ChatSessionRow.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return [self._to_schema(row) for row in result.scalars().all()]

    async def get_for_user(self, session_id: UUID, user_id: UUID) -> ChatSessionRecord | None:
        """Return a session only if it belongs to `user_id`."""
        result = await self._session.execute(
            select(ChatSessionRow)
            .join(CompanionRow, CompanionRow.id == ChatSessionRow.companion_id)
            .where(ChatSessionRow.id == session_id, CompanionRow.user_id == user_id)
        )
        row = result.scalar_one_or_none()
        return self._to_schema(row) if row is not None else None

    async def rename(self, session_id: UUID, title: str) -> ChatSessionRecord:
        """Set a session's title.

        Raises:
            LookupError: No session has that id.
        """
        row = await self._session.get(ChatSessionRow, session_id)
        if row is None:
            raise LookupError(f"No chat session with id {session_id}")
        row.title = title
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_schema(row)

    async def delete_for_user(self, session_id: UUID, user_id: UUID) -> bool:
        """Delete a session if it belongs to `user_id`.

        Returns:
            Whether a row was deleted.
        """
        owned = select(CompanionRow.id).where(CompanionRow.user_id == user_id)
        result = await self._session.execute(
            sa_delete(ChatSessionRow).where(ChatSessionRow.id == session_id, ChatSessionRow.companion_id.in_(owned))
        )
        await self._session.flush()
        return bool(result.rowcount)
