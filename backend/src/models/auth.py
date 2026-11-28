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


class UserPublic(BaseModel):
    """The user as clients may see it. Deliberately has no credential fields."""

    id: UUID = Field(description="Primary key.")
    email: str = Field(description="Normalized email.")
    tier: str = Field(description="Subscription tier.")
    created_at: datetime = Field(description="Creation time (UTC).")
