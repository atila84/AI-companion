"""The signed-in user's own usage against their fair-use limits (S4.2.3)."""

from fastapi import APIRouter, Depends

from src.api.deps import get_current_user, get_fair_use_service
from src.models.auth import UserPublic
from src.models.usage import UsageSnapshot
from src.services.usage.fair_use import FairUseService

router = APIRouter(prefix="/api/usage", tags=["usage"])


@router.get("")
async def my_usage(
    user: UserPublic = Depends(get_current_user),
    fair_use: FairUseService = Depends(get_fair_use_service),
) -> UsageSnapshot:
    """How much of today's allowance the signed-in user has used. Counts and a budget percentage, never dollars."""
    return await fair_use.snapshot(user.id, user.tier)
