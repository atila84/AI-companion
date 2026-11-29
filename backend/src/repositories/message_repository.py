"""Persistence for chat messages. Encrypts on write and decrypts on read, so
services only ever see plaintext and the database only ever sees ciphertext."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from src.models.message import MediaType, MessageRecord, Role
from src.repositories.encryption import ContentCipher
from src.repositories.orm import ChatSessionRow, MessageRow


class MessageRepository:
    """Messages within chat sessions.

    Not a `SQLAlchemyRepository` subclass: the generic `add`/`get` would copy
    ciphertext columns straight into the Pydantic model.
    """

    def __init__(self, session: AsyncSession, cipher: ContentCipher) -> None:
        """Initialize the repository.

        Args:
            session: The session to read and write through.
            cipher: Encrypts content before it is stored.
        """
        self._session = session
        self._cipher = cipher

    def _to_record(self, row: MessageRow) -> MessageRecord:
        return MessageRecord(
            id=row.id,
            session_id=row.session_id,
            role=row.role,  # type: ignore[arg-type]
            content=self._cipher.decrypt(row.content_ciphertext),
            media_url=self._cipher.decrypt(row.media_url_ciphertext) if row.media_url_ciphertext else None,
            media_type=row.media_type,  # type: ignore[arg-type]
            token_count=row.token_count,
            created_at=row.created_at,
        )

    async def add(
        self,
        *,
        session_id: UUID,
        role: Role,
        content: str,
        media_url: str | None = None,
        media_type: MediaType | None = None,
        token_count: int | None = None,
    ) -> MessageRecord:
        """Store a message and bump its session's `last_message_at`.

        Args:
            session_id: The chat session.
            role: Who wrote it.
            content: Plaintext; encrypted here.
            media_url: Generated media URL, plaintext; encrypted here.
            media_type: Required exactly when `media_url` is given.
            token_count: Approximate size, if known.

        Returns:
            The stored message, decrypted.
        """
        row = MessageRow(
            session_id=session_id,
            role=role,
            content_ciphertext=self._cipher.encrypt(content),
            media_url_ciphertext=self._cipher.encrypt(media_url) if media_url else None,
            media_type=media_type if media_url else None,
            token_count=token_count,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        await self._session.execute(
            update(ChatSessionRow).where(ChatSessionRow.id == session_id).values(last_message_at=func.clock_timestamp())
        )
        await self._session.flush()
        return self._to_record(row)

    async def list_after(self, session_id: UUID, after: datetime | None, *, limit: int) -> list[MessageRecord]:
        """Return the oldest `limit` messages created after `after`, oldest first.

        Args:
            session_id: The chat session.
            after: Exclusive lower bound on `created_at`; `None` means from the start.
            limit: Maximum messages to return.
        """
        query = select(MessageRow).where(MessageRow.session_id == session_id)
        if after is not None:
            query = query.where(MessageRow.created_at > after)
        result = await self._session.execute(
            query.order_by(MessageRow.created_at, MessageRow.id).limit(limit)
        )
        return [self._to_record(row) for row in result.scalars().all()]

    async def list_recent(
        self, session_id: UUID, *, limit: int, after: datetime | None = None
    ) -> list[MessageRecord]:
        """Return the newest `limit` messages of a session, oldest first.

        Args:
            session_id: The chat session.
            limit: Maximum messages to return.
            after: If given, only messages created after it (exclusive).
        """
        query = select(MessageRow).where(MessageRow.session_id == session_id)
        if after is not None:
            query = query.where(MessageRow.created_at > after)
        result = await self._session.execute(
            query.order_by(MessageRow.created_at.desc(), MessageRow.id.desc())
            .limit(limit)
        )
        return [self._to_record(row) for row in reversed(result.scalars().all())]
