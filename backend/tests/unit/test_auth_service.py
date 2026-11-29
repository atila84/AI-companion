"""Unit tests for `AuthService`, the schemas, the hasher and the rate limiter (S1.2.1).

The repository is faked, so none of this touches a database.
"""

from pydantic import SecretStr
import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from src.api.rate_limit import RateLimiter
from src.models.auth import UserPublic, UserRecord, RegisterRequest
from src.repositories.user_repository import DuplicateEmailError
from src.services.auth_service import AuthService, EmailAlreadyRegisteredError, normalize_email
from src.services.password_hasher import Argon2PasswordHasher

GOOD_PASSWORD = "correct horse battery"


class FakeUsers:
    """In-memory stand-in for `UserRepository`."""

    def __init__(self, race: bool = False) -> None:
        self.rows: dict[str, UserRecord] = {}
        self.race = race

    async def mark_email_verified(self, user_id: object) -> None:
        for key, user in self.rows.items():
            if user.id == user_id and user.email_verified_at is None:
                self.rows[key] = user.model_copy(update={"email_verified_at": datetime.now(timezone.utc)})

    async def get_by_email(self, email: str) -> UserRecord | None:
        return self.rows.get(email)

    async def create(self, *, email: str, password_hash: str) -> UserRecord:
        if self.race or email in self.rows:
            raise DuplicateEmailError(email)
        record = UserRecord(
            id=uuid.uuid4(),
            email=email,
            password_hash=password_hash,
            tier="free",
            created_at=datetime.now(timezone.utc),
        )
        self.rows[email] = record
        return record


class FakeHasher:
    def __init__(self) -> None:
        self.burned = 0

    def burn(self, password: str) -> None:
        self.burned += 1

    def hash(self, password: str) -> str:
        return f"hashed::{password}"

    def verify(self, password_hash: str, password: str) -> bool:
        return password_hash == f"hashed::{password}"


class CommitCounter:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self) -> None:
        self.calls += 1


def _service(users: FakeUsers | None = None) -> tuple[AuthService, FakeUsers, CommitCounter]:
    users = users or FakeUsers()
    commit = CommitCounter()
    return AuthService(users, FakeHasher(), commit), users, commit  # type: ignore[arg-type]


def _request(email: str = "Ada@Example.com", password: str = GOOD_PASSWORD) -> RegisterRequest:
    return RegisterRequest(email=email, password=password)


# --- AuthService ---------------------------------------------------------


async def test_register_stores_a_hash_never_the_password() -> None:
    service, users, _ = _service()

    await service.register(_request())

    stored = users.rows["ada@example.com"]
    assert stored.password_hash != GOOD_PASSWORD
    assert GOOD_PASSWORD in (stored.password_hash or ""), "FakeHasher output, proving the hasher was used"


async def test_register_normalizes_email() -> None:
    service, users, _ = _service()

    user = await service.register(_request(email="  Ada@Example.COM "))

    assert user.email == "ada@example.com"
    assert "ada@example.com" in users.rows


async def test_register_commits_once() -> None:
    service, _, commit = _service()

    await service.register(_request())

    assert commit.calls == 1


async def test_register_response_has_no_credential_fields() -> None:
    service, _, _ = _service()

    user = await service.register(_request())

    assert isinstance(user, UserPublic)
    dumped = user.model_dump_json()
    # The strict form of "no credentials": no hash, never the password's value, and the exact set of fields is pinned.
    # `has_password` is a harmless boolean (the account panel needs it to know how to ask for proof); a field that
    # could hold a secret would change this set and fail here.
    assert "hash" not in dumped and _request().password.get_secret_value() not in dumped
    assert set(user.model_dump()) == {"id", "email", "tier", "created_at", "has_password", "email_verified"}
    assert user.has_password is True


async def test_duplicate_email_is_rejected_case_insensitively() -> None:
    service, _, commit = _service()
    await service.register(_request(email="ada@example.com"))

    with pytest.raises(EmailAlreadyRegisteredError):
        await service.register(_request(email="ADA@example.com"))

    assert commit.calls == 1, "the rejected attempt must not commit"


async def test_lost_race_surfaces_as_already_registered() -> None:
    """Two concurrent registrations pass the pre-check; the DB constraint decides."""
    service, _, commit = _service(FakeUsers(race=True))

    with pytest.raises(EmailAlreadyRegisteredError):
        await service.register(_request())

    assert commit.calls == 0


def test_normalize_email() -> None:
    assert normalize_email("  A@B.Com ") == "a@b.com"


# --- Schemas -------------------------------------------------------------


@pytest.mark.parametrize("password", ["", "short", "x" * 11, "x" * 129])
def test_password_length_bounds_are_enforced(password: str) -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(email="a@example.com", password=password)


@pytest.mark.parametrize("password", ["x" * 12, "x" * 128])
def test_password_length_boundaries_are_accepted(password: str) -> None:
    RegisterRequest(email="a@example.com", password=password)


def test_invalid_email_is_rejected() -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(email="not-an-email", password=GOOD_PASSWORD)


def test_password_is_not_revealed_by_repr() -> None:
    request = _request()

    assert GOOD_PASSWORD not in repr(request)
    assert GOOD_PASSWORD not in str(request)
    assert GOOD_PASSWORD not in request.model_dump_json()


# --- Argon2 hasher -------------------------------------------------------


def test_argon2_round_trip() -> None:
    hasher = Argon2PasswordHasher()

    hashed = hasher.hash(GOOD_PASSWORD)

    assert hashed.startswith("$argon2id$")
    assert hasher.verify(hashed, GOOD_PASSWORD) is True
    assert hasher.verify(hashed, "wrong password!!") is False


def test_argon2_salts_each_hash() -> None:
    hasher = Argon2PasswordHasher()

    assert hasher.hash(GOOD_PASSWORD) != hasher.hash(GOOD_PASSWORD)


def test_argon2_verify_rejects_a_malformed_hash_without_raising() -> None:
    assert Argon2PasswordHasher().verify("not-a-hash", GOOD_PASSWORD) is False


# --- Rate limiter --------------------------------------------------------


def test_limiter_allows_up_to_the_limit_then_blocks() -> None:
    limiter = RateLimiter(max_requests=2, window_seconds=10)

    assert limiter.check("ip", now=0) is None
    assert limiter.check("ip", now=1) is None
    retry = limiter.check("ip", now=2)

    assert retry is not None and retry == pytest.approx(8)


def test_limiter_window_slides() -> None:
    limiter = RateLimiter(max_requests=1, window_seconds=10)
    limiter.check("ip", now=0)

    assert limiter.check("ip", now=5) is not None
    assert limiter.check("ip", now=10.1) is None


def test_limiter_tracks_clients_independently() -> None:
    limiter = RateLimiter(max_requests=1, window_seconds=10)
    limiter.check("a", now=0)

    assert limiter.check("b", now=0) is None


@pytest.mark.parametrize("max_requests,window", [(0, 10), (1, 0), (-1, 5)])
def test_limiter_rejects_nonpositive_bounds(max_requests: int, window: float) -> None:
    with pytest.raises(ValueError):
        RateLimiter(max_requests, window)


# --- Google sign-in (S1.2.2) ---------------------------------------------

from src.services.auth_service import UnverifiedGoogleEmailError  # noqa: E402
from src.services.google_identity import GoogleIdentity, pkce_challenge  # noqa: E402


class FakeGoogleUsers(FakeUsers):
    """`FakeUsers` plus the Google-specific repository methods."""

    async def get_by_google_sub(self, google_sub: str) -> UserRecord | None:
        return next((u for u in self.rows.values() if u.google_sub == google_sub), None)

    async def create(  # type: ignore[override]
        self, *, email: str, password_hash: str | None = None, google_sub: str | None = None
    ) -> UserRecord:
        if self.race or email in self.rows:
            raise DuplicateEmailError(email)
        record = UserRecord(
            id=uuid.uuid4(),
            email=email,
            password_hash=password_hash,
            google_sub=google_sub,
            tier="free",
            created_at=datetime.now(timezone.utc),
        )
        self.rows[email] = record
        return record

    async def link_google_account(self, user_id: uuid.UUID, google_sub: str) -> UserRecord:
        row = next(u for u in self.rows.values() if u.id == user_id)
        updated = row.model_copy(update={"google_sub": google_sub, "password_hash": None})
        self.rows[row.email] = updated
        return updated


def _identity(**overrides: object) -> GoogleIdentity:
    values = {"sub": "g-123", "email": "Ada@Example.com", "email_verified": True} | overrides
    return GoogleIdentity(**values)  # type: ignore[arg-type]


def _google_service(users: FakeGoogleUsers | None = None) -> tuple[AuthService, FakeGoogleUsers, CommitCounter]:
    users = users or FakeGoogleUsers()
    commit = CommitCounter()
    return AuthService(users, FakeHasher(), commit), users, commit  # type: ignore[arg-type]


async def test_google_creates_a_passwordless_account() -> None:
    service, users, commit = _google_service()

    user = await service.sign_in_with_google(_identity())

    assert user.email == "ada@example.com"
    stored = users.rows["ada@example.com"]
    assert stored.password_hash is None and stored.google_sub == "g-123"
    assert commit.calls == 1


async def test_google_returns_an_already_linked_user_without_writing() -> None:
    service, users, commit = _google_service()
    first = await service.sign_in_with_google(_identity())
    commit.calls = 0

    again = await service.sign_in_with_google(_identity())

    assert again.id == first.id
    assert commit.calls == 0


async def test_google_links_an_existing_password_account_and_clears_the_password() -> None:
    """Pre-hijack defense: the password must not survive the owner proving the email."""
    service, users, _ = _google_service()
    registered = await service.register(_request(email="ada@example.com"))

    linked = await service.sign_in_with_google(_identity())

    assert linked.id == registered.id, "linked to the existing account, not a new one"
    stored = users.rows["ada@example.com"]
    assert stored.google_sub == "g-123"
    assert stored.password_hash is None


async def test_google_matches_the_existing_account_case_insensitively() -> None:
    service, users, _ = _google_service()
    await service.register(_request(email="ada@example.com"))

    await service.sign_in_with_google(_identity(email="ADA@EXAMPLE.COM"))

    assert len(users.rows) == 1


async def test_google_refuses_an_unverified_email_and_writes_nothing() -> None:
    service, users, commit = _google_service()
    await service.register(_request(email="ada@example.com"))
    commit.calls = 0

    with pytest.raises(UnverifiedGoogleEmailError):
        await service.sign_in_with_google(_identity(email_verified=False))

    assert users.rows["ada@example.com"].google_sub is None, "must not link on an unverified email"
    assert commit.calls == 0


async def test_google_signup_race_falls_back_to_linking() -> None:
    """Two first sign-ins for one email: the loser links to the winner's row."""

    class RacyUsers(FakeGoogleUsers):
        async def get_by_email(self, email: str) -> UserRecord | None:
            # Invisible on the pre-check, present by the time the insert collides.
            if not self.looked_up:
                self.looked_up = True
                return None
            return await super().get_by_email(email)

        looked_up = False

    users = RacyUsers()
    winner = await FakeGoogleUsers.create(users, email="ada@example.com", password_hash="h")
    service, _, commit = _google_service(users)

    user = await service.sign_in_with_google(_identity())

    assert user.id == winner.id
    assert users.rows["ada@example.com"].google_sub == "g-123"
    assert commit.calls == 1


def test_pkce_challenge_matches_the_rfc_7636_test_vector() -> None:
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"

    assert pkce_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


# --- Login (S1.2.3) ------------------------------------------------------

from src.models.auth import LoginRequest  # noqa: E402
from src.services.auth_service import InvalidCredentialsError  # noqa: E402


def _login(email: str = "ada@example.com", password: str = GOOD_PASSWORD) -> LoginRequest:
    return LoginRequest(email=email, password=password)


async def test_login_succeeds_with_the_right_password_case_insensitively() -> None:
    service, _, _ = _service()
    registered = await service.register(_request(email="ada@example.com"))

    user = await service.login(_login(email="ADA@Example.com"))

    assert user.id == registered.id


async def test_login_rejects_a_wrong_password() -> None:
    service, _, _ = _service()
    await service.register(_request(email="ada@example.com"))

    with pytest.raises(InvalidCredentialsError):
        await service.login(_login(password="not the password"))


async def test_login_for_an_unknown_email_burns_hash_time_and_fails_identically() -> None:
    """Timing must not reveal which emails have accounts."""
    users, hasher = FakeUsers(), FakeHasher()
    service = AuthService(users, hasher, CommitCounter())  # type: ignore[arg-type]

    with pytest.raises(InvalidCredentialsError):
        await service.login(_login(email="nobody@example.com"))

    assert hasher.burned == 1


async def test_login_for_a_google_only_account_fails_like_any_other_miss() -> None:
    users, hasher = FakeGoogleUsers(), FakeHasher()
    service = AuthService(users, hasher, CommitCounter())  # type: ignore[arg-type]
    await service.sign_in_with_google(_identity())

    with pytest.raises(InvalidCredentialsError):
        await service.login(_login(password="anything at all"))

    assert hasher.burned == 1


def test_login_request_does_not_enforce_the_registration_password_policy() -> None:
    """An account made under an older, looser policy must still be able to sign in."""
    LoginRequest(email="a@example.com", password="short")


def test_argon2_burn_does_not_raise() -> None:
    Argon2PasswordHasher().burn("whatever")


def test_has_password_tells_a_google_only_account_apart_without_exposing_anything() -> None:
    from datetime import datetime, timezone
    import uuid

    base = dict(id=uuid.uuid4(), email="a@example.com", google_sub=None, tier="free", created_at=datetime.now(timezone.utc))
    with_pw = UserRecord(password_hash="$argon2id$x", **base)  # type: ignore[arg-type]
    google = UserRecord(password_hash=None, **base)  # type: ignore[arg-type]

    assert UserPublic.model_validate(with_pw, from_attributes=True).has_password is True
    assert UserPublic.model_validate(google, from_attributes=True).has_password is False
    assert "argon2" not in UserPublic.model_validate(with_pw, from_attributes=True).model_dump_json()


async def test_google_sign_in_counts_as_a_verified_address() -> None:
    service, users, _ = _google_service()

    user = await service.sign_in_with_google(_identity())

    assert user.email_verified is True
    assert users.rows["ada@example.com"].email_verified_at is not None


async def test_a_password_account_that_later_signs_in_with_google_becomes_verified() -> None:
    service, users, _ = _google_service()
    await service.register(RegisterRequest(email="ada@example.com", password=SecretStr("correct horse battery")))
    assert users.rows["ada@example.com"].email_verified_at is None

    await service.sign_in_with_google(_identity())

    assert users.rows["ada@example.com"].email_verified_at is not None
