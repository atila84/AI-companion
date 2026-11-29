"""Named chat sessions (S1.3.2)."""

from collections.abc import Awaitable, Callable
from uuid import UUID

from src.models.chat_session import ChatSessionPublic
from src.repositories.chat_session_repository import ChatSessionRepository
from src.services.companion_service import CompanionService


class ChatSessionNotFoundError(Exception):
    """Raised when a session does not exist *or belongs to someone else*.

    One error for both, so a caller cannot probe for other users' ids.
    """


class ChatSessionService:
    """Create, list, rename and delete a user's chat threads."""

    def __init__(
        self,
        sessions: ChatSessionRepository,
        companions: CompanionService,
        commit: Callable[[], Awaitable[None]],
    ) -> None:
        """Initialize the service.

        Args:
            sessions: Chat session persistence.
            companions: Resolves the user's companion, creating the default on first use.
            commit: Commits the current transaction.
        """
        self._sessions = sessions
        self._companions = companions
        self._commit = commit

    async def list(
        self, user_id: UUID, *, companion_id: UUID | None = None, limit: int = 100, offset: int = 0
    ) -> list[ChatSessionPublic]:
        """Return the user's sessions, most recently active first."""
        rows = await self._sessions.list_for_user(user_id, companion_id=companion_id, limit=limit, offset=offset)
        return [ChatSessionPublic.model_validate(r, from_attributes=True) for r in rows]

    async def create(self, user_id: UUID, title: str, companion_id: UUID | None = None) -> ChatSessionPublic:
        """Start a new thread with the user's companion.

        Args:
            user_id: The signed-in user.
            title: Already-cleaned title.
            companion_id: Who the thread is with; `None` means the oldest companion.

        Returns:
            The new session.

        Raises:
            CompanionNotFoundError: Not found, or not the user's.
        """
        companion = await self._companions.resolve(user_id, companion_id)
        record = await self._sessions.add(companion_id=companion.id, title=title)
        await self._commit()
        return ChatSessionPublic.model_validate(record, from_attributes=True)

    async def rename(self, user_id: UUID, session_id: UUID, title: str) -> ChatSessionPublic:
        """Rename a session.

        Raises:
            ChatSessionNotFoundError: Not found, or not the user's.
        """
        if await self._sessions.get_for_user(session_id, user_id) is None:
            raise ChatSessionNotFoundError(str(session_id))
        record = await self._sessions.rename(session_id, title)
        await self._commit()
        return ChatSessionPublic.model_validate(record, from_attributes=True)

    async def delete(self, user_id: UUID, session_id: UUID) -> None:
        """Delete a session.

        Raises:
            ChatSessionNotFoundError: Not found, or not the user's.
        """
        if not await self._sessions.delete_for_user(session_id, user_id):
            raise ChatSessionNotFoundError(str(session_id))
        await self._commit()
