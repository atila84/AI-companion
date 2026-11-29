"""Companion and persona routes (S1.3.1)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from src.api.cookies import require_csrf
from src.api.deps import get_companion_service, get_current_user, get_entitlements
from src.models.auth import UserPublic
from src.models.companion import CompanionPublic, PersonaPublic, UpdateCompanionRequest
from src.services.age_verification.base import AgeVerificationRequiredError
from src.services.billing.entitlements import Entitlements, UpgradeRequiredError
from src.services.chat_service import AGE_VERIFICATION_REQUIRED
from src.services.companion_service import CompanionNotFoundError, CompanionService, PersonaNotFoundError

router = APIRouter(tags=["companions"])


@router.get("/api/personas/starters")
async def list_starters(service: CompanionService = Depends(get_companion_service)) -> list[PersonaPublic]:
    """List the starter personas. Public: nothing here is user-specific."""
    return await service.list_starters()


@router.get("/api/companions")
async def list_companions(
    user: UserPublic = Depends(get_current_user),
    service: CompanionService = Depends(get_companion_service),
) -> list[CompanionPublic]:
    """List the signed-in user's companions, creating the default one on first call."""
    return await service.list_for_user(user.id)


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
    if body.mode == "intimate":
        try:
            entitlements.require(user.tier, "uncensored")
        except UpgradeRequiredError as exc:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "upgrade_required", headers={"X-Required-Tier": exc.needed_tier}
            ) from None
    try:
        return await service.update(user.id, companion_id, body)
    except CompanionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Companion not found") from None
    except PersonaNotFoundError:
        raise HTTPException(422, "Persona not found") from None
    except AgeVerificationRequiredError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, AGE_VERIFICATION_REQUIRED) from None
