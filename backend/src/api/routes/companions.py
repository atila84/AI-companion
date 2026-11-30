"""Companion and persona routes (S1.3.1)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status

from src.api.cookies import require_csrf
from src.api.deps import get_companion_service, get_current_user, get_entitlements
from src.models.auth import UserPublic
from src.models.companion import CompanionPublic, CreateCompanionRequest, PersonaPublic, UpdateCompanionRequest
from src.services.age_verification.base import AgeVerificationRequiredError
from src.services.billing.entitlements import Entitlements, UpgradeRequiredError
from src.services.chat_service import AGE_VERIFICATION_REQUIRED
from src.services.companion_service import (
    MAX_COMPANIONS,
    CompanionLimitError,
    CompanionNotFoundError,
    CompanionService,
    PersonaNotFoundError,
)

router = APIRouter(tags=["companions"])


def _require_tier_for_mode(mode: str | None, user: UserPublic, entitlements: Entitlements) -> None:
    """Refuse the 18+ mode to a tier that does not include it (403 `upgrade_required`)."""
    if mode != "intimate":
        return
    try:
        entitlements.require(user.tier, "uncensored")
    except UpgradeRequiredError as exc:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "upgrade_required", headers={"X-Required-Tier": exc.needed_tier}
        ) from None


@router.get("/api/personas/starters")
async def list_starters(service: CompanionService = Depends(get_companion_service)) -> list[PersonaPublic]:
    """List the starter personas. Public: nothing here is user-specific."""
    return await service.list_starters()


@router.get("/api/companions")
async def list_companions(
    existing_only: bool = False,
    user: UserPublic = Depends(get_current_user),
    service: CompanionService = Depends(get_companion_service),
) -> list[CompanionPublic]:
    """List the signed-in user's companions, oldest first.

    Creates the default one on first call, unless `existing_only`: the gallery lets people choose who they meet.
    """
    return await service.list_for_user(user.id, create_default=not existing_only)


@router.patch("/api/companions/{companion_id}", dependencies=[Depends(require_csrf)])
async def update_companion(
    companion_id: UUID,
    body: UpdateCompanionRequest,
    user: UserPublic = Depends(get_current_user),
    service: CompanionService = Depends(get_companion_service),
    entitlements: Entitlements = Depends(get_entitlements),
) -> CompanionPublic:
    """Rename a companion, switch its persona, or change its mode.

    Args:
        companion_id: The companion to change.
        body: Fields to change.
        user: The signed-in user.
        service: Injected companion service.

    Returns:
        The updated companion.

    Raises:
        HTTPException: 404 if the companion is not the user's, 422 if the persona is unavailable, 403
            (`age_verification_required`) when entering the 18+ mode without a verified age check.
    """
    _require_tier_for_mode(body.mode, user, entitlements)
    try:
        return await service.update(user.id, companion_id, body)
    except CompanionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Companion not found") from None
    except PersonaNotFoundError:
        raise HTTPException(422, "Persona not found") from None
    except AgeVerificationRequiredError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, AGE_VERIFICATION_REQUIRED) from None


@router.post("/api/companions", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_csrf)])
async def create_companion(
    body: CreateCompanionRequest,
    user: UserPublic = Depends(get_current_user),
    service: CompanionService = Depends(get_companion_service),
    entitlements: Entitlements = Depends(get_entitlements),
) -> CompanionPublic:
    """Start a companion with its own chats, mode and memory.

    The 18+ mode must be asked for explicitly, and needs the tier (403 `upgrade_required`) and then a
    verified age check (403 `age_verification_required`). 422 if the persona is unavailable, 409 at the cap.
    """
    _require_tier_for_mode(body.mode, user, entitlements)
    try:
        return await service.create(user.id, body)
    except PersonaNotFoundError:
        raise HTTPException(422, "Persona not found") from None
    except AgeVerificationRequiredError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, AGE_VERIFICATION_REQUIRED) from None
    except CompanionLimitError:
        raise HTTPException(status.HTTP_409_CONFLICT, f"You can have at most {MAX_COMPANIONS} companions") from None


@router.delete(
    "/api/companions/{companion_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf)]
)
async def delete_companion(
    companion_id: UUID,
    user: UserPublic = Depends(get_current_user),
    service: CompanionService = Depends(get_companion_service),
) -> Response:
    """Delete a companion with its chats and memory, permanently. 404 if it is not the user's."""
    await service.delete(user.id, companion_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
