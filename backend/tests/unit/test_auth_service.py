"""Unit tests for `AuthService`, the schemas, the hasher and the rate limiter (S1.2.1).

The repository is faked, so none of this touches a database.
"""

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
    assert "password" not in dumped and "hash" not in dumped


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
