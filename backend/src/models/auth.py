"""Data contracts for accounts and registration (S1.2.1).

Three shapes on purpose, so a password hash cannot leak by accident:

- `RegisterRequest` — what a visitor sends. The password is a `SecretStr`, so
  it renders as `**********` in logs, tracebacks and `repr()`.
- `UserRecord` — what the repository returns. The only model that carries
  `password_hash`.
- `UserPublic` — what leaves the API. It has no hash field at all, so there is
  nothing to forget to exclude.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr

MIN_PASSWORD_LENGTH = 12
#: Upper bound exists to stop a multi-megabyte "password" being fed to Argon2.
MAX_PASSWORD_LENGTH = 128


class RegisterRequest(BaseModel):
    """Body of `POST /api/auth/register`."""

    email: EmailStr = Field(description="Account email; compared case-insensitively.")
    password: SecretStr = Field(
        min_length=MIN_PASSWORD_LENGTH,
        max_length=MAX_PASSWORD_LENGTH,
        description=f"{MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} characters.",
    )
    accepted_terms_version: str | None = Field(
        default=None, max_length=32, description="The Terms/Privacy version the person accepted (required in production)."
    )


class UserRecord(BaseModel):
    """A user row as the repository returns it. Never serialize this to a client."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(description="Primary key.")
    email: str = Field(description="Normalized (lowercased) email.")
    password_hash: str | None = Field(
        description="Argon2id hash; `None` for accounts created via Google sign-in."
    )
    google_sub: str | None = Field(default=None, description="Google account id, if linked.")
    tier: str = Field(description="Subscription tier.")
    created_at: datetime = Field(description="Creation time (UTC).")
    email_verified_at: datetime | None = Field(default=None, description="When ownership of the email was proved.")

    @property
    def email_verified(self) -> bool:
        """Whether the person has proved they own the address."""
        return self.email_verified_at is not None

    @property
    def has_password(self) -> bool:
        """Whether a password is set (a Google-only account has none)."""
        return self.password_hash is not None


class UserPublic(BaseModel):
    """The user as clients may see it. Deliberately has no credential fields."""

    id: UUID = Field(description="Primary key.")
    email: str = Field(description="Normalized email.")
    tier: str = Field(description="Subscription tier.")
    created_at: datetime = Field(description="Creation time (UTC).")
    has_password: bool = Field(
        default=True, description="Whether the account has a password; a Google-only account confirms by email instead."
    )
    email_verified: bool = Field(default=False, description="Whether the person has proved they own the address.")


class VerifyEmailRequest(BaseModel):
    """Body of `POST /api/auth/verify-email`."""

    token: str = Field(min_length=1, max_length=200, description="The token from the emailed link.")


class LoginRequest(BaseModel):
    """Body of `POST /api/auth/login`.

    No minimum length: login must not reveal the password policy, and accounts
    created under an older policy must still be able to sign in.
    """

    email: EmailStr = Field(description="Account email; compared case-insensitively.")
    password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH, description="Account password.")


class SessionRecord(BaseModel):
    """An `auth_sessions` row as the repository returns it. Internal only.

    Holds token *hashes*; the tokens themselves exist only in the user's cookies.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(description="Primary key.")
    user_id: UUID = Field(description="Owner.")
    access_token_hash: str = Field(description="SHA-256 of the current access token.")
    refresh_token_hash: str = Field(description="SHA-256 of the current refresh token.")
    previous_refresh_token_hash: str | None = Field(
        description="Hash of the refresh token just rotated out; presenting it again means theft."
    )
    access_expires_at: datetime = Field(description="When the access token stops working.")
    refresh_expires_at: datetime = Field(description="When the whole session must be re-established.")
    revoked_at: datetime | None = Field(description="Set on logout or detected token reuse.")
    created_at: datetime = Field(description="Creation time (UTC).")


class SessionTokens(BaseModel):
    """Freshly issued credentials, destined for cookies. Never persisted in this form."""

    access_token: SecretStr = Field(description="Short-lived bearer for API calls.")
    refresh_token: SecretStr = Field(description="Long-lived, single-use token that mints a new pair.")
    csrf_token: str = Field(description="Double-submit CSRF value, readable by page JavaScript.")
    access_expires_at: datetime = Field(description="Access token expiry.")
    refresh_expires_at: datetime = Field(description="Refresh token expiry.")


class ForgotPasswordRequest(BaseModel):
    """Body of `POST /api/auth/forgot-password`."""

    email: EmailStr = Field(description="The address to send a reset link to, if it has an account.")


class ResetPasswordRequest(BaseModel):
    """Body of `POST /api/auth/reset-password`."""

    token: str = Field(min_length=20, max_length=200, description="The token from the emailed link.")
    new_password: SecretStr = Field(
        min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH,
        description=f"{MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} characters.",
    )


class ChangePasswordRequest(BaseModel):
    """Body of `POST /api/auth/change-password`."""

    current_password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    new_password: SecretStr = Field(
        min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH,
        description=f"{MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} characters.",
    )
