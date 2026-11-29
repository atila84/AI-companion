"""Memory management routes (F2.3): see and control what the companion remembers."""

from fastapi import APIRouter, Depends

from src.api.deps import get_current_user, get_memory_service
from src.models.auth import UserPublic
from src.models.memory import MemoryFactPublic
from src.services.memory_service import MemoryService

router = APIRouter(prefix="/api/memory", tags=["memory"])


@router.get("/facts")
async def list_facts(
    user: UserPublic = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
) -> list[MemoryFactPublic]:
    """List everything the signed-in user's companion remembers, pinned first."""
    return await service.list_facts(user.id)
