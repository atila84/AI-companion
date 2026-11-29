"""Terms of Service and Privacy Policy, and recording acceptance (S6.5.1)."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from src.api.cookies import require_csrf
from src.api.deps import get_commit, get_current_user, get_user_repository
from src.models.auth import UserPublic
from src.repositories.user_repository import UserRepository

router = APIRouter(prefix="/api/legal", tags=["legal"])

#: Bump this whenever TERMS.md or PRIVACY.md change in a way that matters: every user is then asked to accept again.
LEGAL_VERSION = "2026-11-29"
_DIR = Path(__file__).resolve().parent.parent.parent / "legal"


class LegalDocuments(BaseModel):
    """The current documents. Public: people read them before they have an account."""

    version: str
    terms_markdown: str
    privacy_markdown: str


class LegalStatus(BaseModel):
    """Where one user stands."""

    version: str = Field(description="The current version.")
    accepted_version: str | None
    accepted_at: datetime | None
    up_to_date: bool


class AcceptRequest(BaseModel):
    """Body of `POST /api/legal/accept`."""

    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1, max_length=32, description="The version being accepted; must be the current one.")


@lru_cache
def _documents() -> LegalDocuments:
    return LegalDocuments(
        version=LEGAL_VERSION,
        terms_markdown=(_DIR / "TERMS.md").read_text(encoding="utf-8"),
        privacy_markdown=(_DIR / "PRIVACY.md").read_text(encoding="utf-8"),
    )


@router.get("")
async def documents() -> LegalDocuments:
    """The current Terms of Service and Privacy Policy."""
    return _documents()


@router.get("/status")
async def my_status(
    user: UserPublic = Depends(get_current_user), users: UserRepository = Depends(get_user_repository)
) -> LegalStatus:
    """Whether the signed-in user has accepted the current version."""
    version, at = await users.terms_of(user.id)
    return LegalStatus(version=LEGAL_VERSION, accepted_version=version, accepted_at=at, up_to_date=version == LEGAL_VERSION)


@router.post("/accept", dependencies=[Depends(require_csrf)])
async def accept(
    body: AcceptRequest,
    user: UserPublic = Depends(get_current_user),
    users: UserRepository = Depends(get_user_repository),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
) -> LegalStatus:
    """Record acceptance of the current version. 409 if the client is accepting an out-of-date one."""
    if body.version != LEGAL_VERSION:
        raise HTTPException(status.HTTP_409_CONFLICT, "outdated_version")
    await users.record_terms(user.id, LEGAL_VERSION)
    await commit()
    return await my_status(user, users)
