"""Custom persona routes (S2.5.2). Starters are listed by `routes/companions.py`."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status

from src.api.cookies import require_csrf
from src.api.deps import get_current_user, get_entitlements, get_persona_service
from src.models.auth import UserPublic
from src.models.companion import CreatePersonaRequest, PersonaPublic, UpdatePersonaRequest
from src.services.billing.entitlements import Entitlements, UpgradeRequiredError
from src.services.persona_service import (
    FREE_CUSTOM_PERSONAS,
    MAX_CUSTOM_PERSONAS,
    PersonaInUseError,
    PersonaLimitError,
    PersonaNotFoundError,
    PersonaService,
)

router = APIRouter(prefix="/api/personas", tags=["personas"])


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
    try:
        # The first character is free: someone who wrote one has a reason to come back (S7.7).
        if len(await service.list_mine(user.id)) >= FREE_CUSTOM_PERSONAS:
            entitlements.require(user.tier, "persona_authoring")
    except UpgradeRequiredError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "upgrade_required", headers={"X-Required-Tier": exc.needed_tier}) from None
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
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Persona not found") from None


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
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Persona not found") from None
    except PersonaInUseError:
        raise HTTPException(status.HTTP_409_CONFLICT, "A companion is using this persona; switch it first") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
