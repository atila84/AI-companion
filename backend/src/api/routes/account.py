"""Account routes (S6.1): delete your account, download your data."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from src.api.cookies import clear_session_cookies, require_csrf
from src.api.deps import get_account_service, get_auth_rate_limiter, get_current_user
from src.models.auth import UserPublic
from src.services.account_service import AccountService
from src.services.auth_service import InvalidCredentialsError

router = APIRouter(prefix="/api/account", tags=["account"])


class DeleteAccountRequest(BaseModel):
    """Body of `POST /api/account/delete` and `/export`: proof it is the owner."""

    model_config = ConfigDict(extra="forbid")

    password: SecretStr | None = Field(default=None, max_length=128, description="Required if the account has a password.")
    confirm_email: str | None = Field(
        default=None, max_length=320, description="For Google-only accounts: the account email, typed again."
    )


@router.post("/export", dependencies=[Depends(require_csrf), Depends(get_auth_rate_limiter)])
async def export_account(
    body: DeleteAccountRequest,
    user: UserPublic = Depends(get_current_user),
    service: AccountService = Depends(get_account_service),
) -> Response:
    """Download everything the app stores about the signed-in user, as one JSON file.

    Asks for the password again (a stolen session must not be enough to read someone's whole history). The
    response is marked `no-store` so no proxy or browser cache keeps it.
    """
    try:
        data = await service.export(user.id, password=body.password, confirm_email=body.confirm_email)
    except InvalidCredentialsError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "invalid_credentials") from None
    return Response(
        content=data.model_dump_json(indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="my-data.json"', "Cache-Control": "no-store"},
    )


@router.post(
    "/delete", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf), Depends(get_auth_rate_limiter)]
)
async def delete_account(
    body: DeleteAccountRequest,
    response: Response,
    user: UserPublic = Depends(get_current_user),
    service: AccountService = Depends(get_account_service),
) -> Response:
    """Permanently delete the signed-in user's account, chats, memory, characters and sessions.

    Billing is stopped first. Financial and safety records are kept with the person unlinked (tax,
    chargeback defence, SB 243 reporting). A POST rather than a DELETE because a body is required and
    some proxies drop one from DELETE. 403 when the password (or email) does not match; nothing changes.
    """
    try:
        await service.delete(user.id, password=body.password, confirm_email=body.confirm_email)
    except InvalidCredentialsError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "invalid_credentials") from None
    out = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(out)
    return out
