"""Custom persona routes (S2.5.2) and shared characters (S5.2). Starters are listed by `routes/companions.py`."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from src.api.cookies import require_csrf
from src.api.deps import get_current_user, get_entitlements, get_optional_user, get_persona_service, limit_share_reports
from src.models.auth import UserPublic
from src.models.share import ReportSharedRequest
from src.models.companion import CreatePersonaRequest, PersonaPublic, SharedPersonaPublic, UpdatePersonaRequest
from src.services.billing.entitlements import Entitlements, UpgradeRequiredError
from src.services.persona_service import (
    FREE_CUSTOM_PERSONAS,
    MAX_CUSTOM_PERSONAS,
    PersonaInUseError,
    PersonaLimitError,
    PersonaNotFoundError,
    PersonaNotShareableError,
    PersonaService,
)

router = APIRouter(prefix="/api/personas", tags=["personas"])
#: Public: anyone holding a link may look; making it yours needs an account.
shared_router = APIRouter(prefix="/api/shared", tags=["personas"])

_NOT_FOUND = "Persona not found"


async def _require_authoring_allowance(user: UserPublic, service: PersonaService, entitlements: Entitlements) -> None:
    """Refuse a new character beyond the free one without a plan that includes authoring (S7.7); copies count too."""
    try:
        if len(await service.list_mine(user.id)) >= FREE_CUSTOM_PERSONAS:
            entitlements.require(user.tier, "persona_authoring")
    except UpgradeRequiredError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "upgrade_required", headers={"X-Required-Tier": exc.needed_tier}) from None


@router.get("/mine")
async def list_my_personas(
    user: UserPublic = Depends(get_current_user), service: PersonaService = Depends(get_persona_service)
) -> list[PersonaPublic]:
    """List the signed-in user's own personas."""
    return await service.list_mine(user.id)


@router.post("", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_csrf)])
async def create_persona(
    body: CreatePersonaRequest,
    user: UserPublic = Depends(get_current_user),
    service: PersonaService = Depends(get_persona_service),
    entitlements: Entitlements = Depends(get_entitlements),
) -> PersonaPublic:
    """Save a custom persona. Its text is not screened; it can never override the system rules."""
    # The first character is free: someone who wrote one has a reason to come back (S7.7).
    await _require_authoring_allowance(user, service, entitlements)
    try:
        return await service.create(user.id, body)
    except PersonaLimitError:
        raise HTTPException(status.HTTP_409_CONFLICT, f"You can have at most {MAX_CUSTOM_PERSONAS} custom personas") from None


@router.patch("/{persona_id}", dependencies=[Depends(require_csrf)])
async def update_persona(
    persona_id: UUID,
    body: UpdatePersonaRequest,
    user: UserPublic = Depends(get_current_user),
    service: PersonaService = Depends(get_persona_service),
) -> PersonaPublic:
    """Edit one of your personas. 404 for a starter or someone else's."""
    try:
        return await service.update(user.id, persona_id, body)
    except PersonaNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NOT_FOUND) from None


@router.delete("/{persona_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf)])
async def delete_persona(
    persona_id: UUID,
    user: UserPublic = Depends(get_current_user),
    service: PersonaService = Depends(get_persona_service),
) -> Response:
    """Delete one of your personas. 409 while a companion is still playing it."""
    try:
        await service.delete(user.id, persona_id)
    except PersonaNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NOT_FOUND) from None
    except PersonaInUseError:
        raise HTTPException(status.HTTP_409_CONFLICT, "A companion is using this persona; switch it first") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{persona_id}/share", dependencies=[Depends(require_csrf)])
async def share_persona(
    persona_id: UUID,
    user: UserPublic = Depends(get_current_user),
    service: PersonaService = Depends(get_persona_service),
) -> PersonaPublic:
    """Share one of your personas under a link (`share_token`). 409 with the reason if it may not be public."""
    try:
        return await service.share(user.id, persona_id)
    except PersonaNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NOT_FOUND) from None
    except PersonaNotShareableError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.delete("/{persona_id}/share", dependencies=[Depends(require_csrf)])
async def unshare_persona(
    persona_id: UUID,
    user: UserPublic = Depends(get_current_user),
    service: PersonaService = Depends(get_persona_service),
) -> PersonaPublic:
    """Stop sharing one of your personas; its link stops working at once."""
    try:
        return await service.unshare(user.id, persona_id)
    except PersonaNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NOT_FOUND) from None


@shared_router.get("/{token}")
async def get_shared_persona(
    token: str,
    viewer: UserPublic | None = Depends(get_optional_user),
    service: PersonaService = Depends(get_persona_service),
) -> SharedPersonaPublic:
    """A shared character, for anyone with the link (counted as a view). 404 for every kind of dead link alike."""
    try:
        return await service.view_shared(token, viewer.id if viewer else None)
    except PersonaNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NOT_FOUND) from None


@shared_router.post("/{token}/copy", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_csrf)])
async def copy_shared_persona(
    token: str,
    user: UserPublic = Depends(get_current_user),
    service: PersonaService = Depends(get_persona_service),
    entitlements: Entitlements = Depends(get_entitlements),
) -> PersonaPublic:
    """Make a shared character your own. Counts as writing one: the first is free."""
    try:
        await service.get_shared(token)  # a dead link is a 404 before any talk of plans
        await _require_authoring_allowance(user, service, entitlements)
        return await service.copy_shared(user.id, token, user.created_at)
    except PersonaNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NOT_FOUND) from None
    except PersonaLimitError:
        raise HTTPException(status.HTTP_409_CONFLICT, f"You can have at most {MAX_CUSTOM_PERSONAS} custom personas") from None


@shared_router.post("/{token}/report", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(limit_share_reports)])
async def report_shared_persona(
    token: str,
    body: ReportSharedRequest,
    request: Request,
    reporter: UserPublic | None = Depends(get_optional_user),
    service: PersonaService = Depends(get_persona_service),
) -> Response:
    """Report a shared character (S5.4). Visitors may too; a signed-in reporter needs the CSRF header.

    The answer is the same whether or not this report changed anything, so it reveals no counts.
    """
    if reporter is not None:
        await require_csrf(request)  # their cookies are sent, so a forged request could report in their name
    try:
        await service.report_shared(token, body.reason, reporter.id if reporter else None)
    except PersonaNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NOT_FOUND) from None
    return Response(status_code=status.HTTP_202_ACCEPTED)
