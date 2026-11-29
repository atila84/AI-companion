"""Memory management routes (F2.3): see and control what the companion remembers."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status

from src.api.cookies import require_csrf
from src.api.deps import get_current_user, get_memory_service
from src.models.auth import UserPublic
from src.models.memory import MemoryFactPublic, MemoryResetResult, ResetMemoryRequest, UpdateFactRequest
from src.services.memory_service import MemoryFactNotFoundError, MemoryService

router = APIRouter(prefix="/api/memory", tags=["memory"])


@router.get("/facts")
async def list_facts(
    user: UserPublic = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
) -> list[MemoryFactPublic]:
    """List everything the signed-in user's companion remembers, pinned first."""
    return await service.list_facts(user.id)


@router.patch("/facts/{fact_id}", dependencies=[Depends(require_csrf)])
async def edit_fact(
    fact_id: UUID,
    body: UpdateFactRequest,
    user: UserPublic = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
) -> MemoryFactPublic:
    """Correct a fact (then protected from automatic overwrite) and/or pin or unpin it. 404 if not yours."""
    try:
        return await service.update(user.id, fact_id, value=body.value, pinned=body.pinned)
    except MemoryFactNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Fact not found") from None


@router.delete("/facts/{fact_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf)])
async def delete_fact(
    fact_id: UUID,
    user: UserPublic = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
) -> Response:
    """Make the companion forget a fact, permanently, including its earlier versions. 404 if not yours."""
    try:
        await service.forget(user.id, fact_id)
    except MemoryFactNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Fact not found") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/reset", dependencies=[Depends(require_csrf)])
async def reset_memory(
    body: ResetMemoryRequest,
    user: UserPublic = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
) -> MemoryResetResult:
    """Wipe everything the companion remembers, permanently (rows are deleted, not flagged).

    Facts, their history and session summaries go; the chats themselves stay.
    Needs `{"confirm": true}` in the body.
    """
    return await service.reset(user.id)
