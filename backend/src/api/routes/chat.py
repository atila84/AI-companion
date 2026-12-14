"""Chat API routes."""

from typing import Literal
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from src.api.cookies import require_csrf
from src.api.deps import (
    get_age_verification_service,
    get_anonymous_chat_limiter,
    get_fair_use_service,
    get_chat_persona,
    get_chat_service,
    get_entitlements,
    get_free_tier_policy,
    get_conversation_service,
    get_optional_user,
)
from src.config import Settings, get_settings
from src.models.auth import UserPublic
from src.models.chat import ChatRequest
from src.models.request_context import RequestContext
from src.personas.base import PersonaConfig
from src.services.age_verification.service import AgeVerificationService
from src.api.rate_limit import RateLimiter
from src.services.billing.entitlements import Entitlements, UpgradeRequiredError
from src.services.provider_router import default_model_id
from src.services.chat_service import AGE_VERIFICATION_REQUIRED, ChatService
from src.services.usage.free_tier import FreeCapacityReached, FreeTierPolicy
from src.services.usage.fair_use import FairUseService, UsageLimitReached
from src.services.chat_session_service import ChatSessionNotFoundError
from src.services.conversation_service import ConversationService, InvalidTurnError
from src.utils.sse import format_sse

router = APIRouter(prefix="/api/chat", tags=["chat"])

#: Stable code for "you have used your allowance"; the UI maps it to a sentence, `Retry-After` says when.
USAGE_LIMIT_REACHED = "usage_limit_reached"
#: Stable code for "this needs a paid tier"; `X-Required-Tier` says which.
UPGRADE_REQUIRED = "upgrade_required"
#: Said in the chat when a picture or video the model understood is not in the user's plan, or today's are used up.
MEDIA_NEEDS_PLAN = "Pictures and videos come with a plan. You can see the plans under Plan & billing."
MEDIA_LIMIT_REACHED = "You've had all your {noun} for today. Ask me again tomorrow."
#: Stable code for "free use has spent its shared budget for today"; paying users never see it.
FREE_CAPACITY_REACHED = "free_capacity_reached"


@router.post("/stream")
async def stream_chat(
    request: ChatRequest,
    http_request: Request,
    chat_service: ChatService = Depends(get_chat_service),
    conversation: ConversationService = Depends(get_conversation_service),
    persona: PersonaConfig = Depends(get_chat_persona),
    user: UserPublic | None = Depends(get_optional_user),
    age: AgeVerificationService = Depends(get_age_verification_service),
    fair_use: FairUseService = Depends(get_fair_use_service),
    anonymous_limiter: RateLimiter = Depends(get_anonymous_chat_limiter),
    entitlements: Entitlements = Depends(get_entitlements),
    free_tier: FreeTierPolicy = Depends(get_free_tier_policy),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    """Stream a companion reply as Server-Sent Events.

    Two modes. **Stateless** (no `session_id`): the client sends the whole
    conversation and nothing is saved. **Saved** (`session_id` set): the client
    sends only the new message; the server loads the history, and saves both
    the message and the reply. Saved mode needs a signed-in user and the CSRF
    header, since it changes stored state with cookie authentication.

    Each event is `data: <StreamChunk JSON>\\n\\n`. A TOKEN chunk carries one
    text fragment; the stream always ends with exactly one DONE chunk, or one
    ERROR chunk if generation failed mid-stream.

    Args:
        request: The conversation, or the one new message in saved mode.
        http_request: The raw request, for the CSRF check.
        chat_service: Injected chat orchestration service.
        conversation: Injected saved-conversation service.
        persona: The signed-in user's companion persona, or the default when anonymous.
        user: The signed-in user, if any.
        age: Answers whether the user is a verified adult.
        fair_use: Enforces the user's tier limits (S4.2.2).
        anonymous_limiter: Bounds what an anonymous visitor can cost, by client address.
        free_tier: Decides which model free use runs on, and bounds what it costs in total (S7.9).
        settings: Says which model a request that names none runs on (S8.3).
        entitlements: Refuses features the user's tier does not include (a no-op until billing is configured).

    Returns:
        A `text/event-stream` response.

    Raises:
        HTTPException: 401/403 for a saved turn without a session or CSRF
            header, 404 for a session that is not the user's, 422 for a
            saved turn that is not exactly one user message.
    """
    # The 18+ tier needs a verified adult, by API as well as UI (S3.1.1). Decided before anything is
    # saved or streamed, so a refused request leaves no trace.
    # A verified adult whose tier includes the 18+ tier gets the adult default when they name no model (S8.3).
    # Filled in before the gates, so they judge the model that will actually run.
    verified = user is not None and await age.is_verified(user.id)
    if request.model_id is None and verified and entitlements.permits(user.tier if user else "free", "uncensored"):
        request = request.model_copy(update={"model_id": default_model_id(settings, persona, adult=True)})

    # What a paid tier unlocks (S4.1.2): media, video, the 18+ tier. Safety is never gated, so a crisis disclosure
    # skips this; a tier check runs before the age check, so someone is asked to subscribe before being asked to verify.
    if not chat_service.is_crisis(request):
        kind = chat_service.generation_kind(request)
        wanted = [f for f, needed in (
            ("media", kind in ("image", "video")),
            ("video", kind == "video"),
            ("uncensored", chat_service.requires_intimate_tier(request, persona)),
        ) if needed]
        try:
            for feature in wanted:
                entitlements.require(user.tier if user else "free", feature)
        except UpgradeRequiredError as exc:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, UPGRADE_REQUIRED,
                headers={"X-Required-Tier": exc.needed_tier, "X-Required-Feature": exc.feature},
            ) from None

    # A crisis disclosure is never refused for age: `ChatService` answers it with resources first (and, for a
    # milder one, then declines only the 18+ model), so safety outranks the gate.
    if not verified and chat_service.requires_intimate_tier(request, persona) and not chat_service.is_crisis(request):
        if user is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, AGE_VERIFICATION_REQUIRED)
        raise HTTPException(status.HTTP_403_FORBIDDEN, AGE_VERIFICATION_REQUIRED)

    # Fair use (S4.2.2), decided before anything is saved or streamed. A crisis disclosure is never limited:
    # safety outranks quotas, exactly as it outranks the age gate.
    tier = user.tier if user else None
    if not chat_service.is_crisis(request):
        try:
            await free_tier.check_capacity(tier)
        except FreeCapacityReached as exc:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS, FREE_CAPACITY_REACHED,
                headers={"Retry-After": str(exc.retry_after_seconds)},
            ) from None
        if user is None:
            retry = anonymous_limiter.check(http_request.client.host if http_request.client else "unknown")
            if retry is not None:
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS, USAGE_LIMIT_REACHED, headers={"Retry-After": str(int(retry) + 1)}
                )
        else:
            try:
                await fair_use.check(user.id, user.tier, chat_service.generation_kind(request))
            except UsageLimitReached as exc:
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS, USAGE_LIMIT_REACHED,
                    headers={"Retry-After": str(exc.retry_after_seconds), "X-Usage-Limit": exc.resource},
                ) from None

    async def media_gate(kind: Literal["image", "video"]) -> str | None:
        """The plan and daily allowance for a picture or video only the model understood (S8.4)."""
        plan_tier = user.tier if user else "free"
        for feature in ("media", "video") if kind == "video" else ("media",):
            if not entitlements.permits(plan_tier, feature):  # type: ignore[arg-type]
                return MEDIA_NEEDS_PLAN
        if user is not None and kind != chat_service.generation_kind(request):  # the route already checked that kind
            try:
                await fair_use.check(user.id, user.tier, kind)
            except UsageLimitReached:
                return MEDIA_LIMIT_REACHED.format(noun="pictures" if kind == "image" else "videos")
        return None

    # After every gate judged what was *asked for*. Fact extraction and summaries use the turn's model, so they follow.
    request = request.model_copy(update={"model_id": free_tier.model_for(tier, request.model_id)})

    if request.session_id is None:
        return StreamingResponse(
            chat_service.stream_response(
                request,
                persona,
                intimate_allowed=verified,
                context=RequestContext(user_id=user.id if user else None),
                media_gate=media_gate,
            ),
            media_type="text/event-stream",
        )

    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to use saved conversations")
    await require_csrf(http_request)
    try:
        turn = await conversation.prepare_turn(user.id, request, fair_use.memory_window_days(user.tier))
    except ChatSessionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found") from None
    except InvalidTurnError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None

    async def events() -> AsyncIterator[str]:
        async for chunk in conversation.stream_turn(turn, persona, intimate_allowed=verified, user_id=user.id, media_gate=media_gate):
            yield format_sse(chunk)

    return StreamingResponse(events(), media_type="text/event-stream")
