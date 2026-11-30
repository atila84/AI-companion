"""Chat session routes (S1.3.2). Distinct from login state, which lives under `/api/auth`."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from src.api.cookies import require_csrf
from src.api.deps import get_session_persona, get_chat_session_service, get_conversation_service, get_current_user, get_free_tier_policy
from src.models.auth import UserPublic
from src.personas.base import PersonaConfig
from src.models.message import MessagePublic
from src.models.chat_session import ChatSessionPublic, CreateChatSessionRequest, RenameChatSessionRequest
from src.services.chat_session_service import ChatSessionNotFoundError, ChatSessionService
from src.services.conversation_service import ConversationService
from src.services.usage.free_tier import FreeTierPolicy

router = APIRouter(prefix="/api/sessions", tags=["chat sessions"])


@router.get("")
async def list_sessions(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    companion_id: UUID | None = None,
    user: UserPublic = Depends(get_current_user),
    service: ChatSessionService = Depends(get_chat_session_service),
) -> list[ChatSessionPublic]:
    """List the signed-in user's chat sessions, most recently active first."""
    return await service.list(user.id, companion_id=companion_id, limit=limit, offset=offset)


@router.post("", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_csrf)])
async def create_session(
    body: CreateChatSessionRequest,
    user: UserPublic = Depends(get_current_user),
    service: ChatSessionService = Depends(get_chat_session_service),
) -> ChatSessionPublic:
    """Start a new named thread with one of the user's companions. 404 if the companion is not theirs."""
    return await service.create(user.id, body.title, body.companion_id)


@router.patch("/{session_id}", dependencies=[Depends(require_csrf)])
async def rename_session(
    session_id: UUID,
    body: RenameChatSessionRequest,
    user: UserPublic = Depends(get_current_user),
    service: ChatSessionService = Depends(get_chat_session_service),
) -> ChatSessionPublic:
    """Rename a thread. 404 if it is not the user's."""
    try:
        return await service.rename(user.id, session_id, body.title)
    except ChatSessionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found") from None


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf)])
async def delete_session(
    session_id: UUID,
    user: UserPublic = Depends(get_current_user),
    service: ChatSessionService = Depends(get_chat_session_service),
) -> Response:
    """Delete a thread. 404 if it is not the user's."""
    try:
        await service.delete(user.id, session_id)
    except ChatSessionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{session_id}/messages")
async def list_messages(
    session_id: UUID,
    limit: int = Query(default=100, ge=1, le=200),
    user: UserPublic = Depends(get_current_user),
    conversation: ConversationService = Depends(get_conversation_service),
) -> list[MessagePublic]:
    """Return a session's newest `limit` messages, oldest first, so a reload can rebuild the chat.

    Media turns carry `media_url` and `media_type`, so images and videos rehydrate.
    404 if the session is not the user's.
    """
    try:
        return await conversation.list_messages(user.id, session_id, limit=limit)
    except ChatSessionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found") from None


@router.post("/{session_id}/close", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(require_csrf)])
async def close_session(
    session_id: UUID,
    user: UserPublic = Depends(get_current_user),
    conversation: ConversationService = Depends(get_conversation_service),
    persona: PersonaConfig = Depends(get_session_persona),
    free_tier: FreeTierPolicy = Depends(get_free_tier_policy),
) -> Response:
    """Tell the server the user has left this thread, so it is summarised for later recall.

    Returns at once (202); the summary is written in the background. Safe to
    call repeatedly or on an empty thread. 404 if it is not the user's.
    """
    try:
        await conversation.close_session(user.id, session_id, persona, free_tier.model_for(user.tier, None))
    except ChatSessionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found") from None
    return Response(status_code=status.HTTP_202_ACCEPTED)
