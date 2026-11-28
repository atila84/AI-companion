"""Unit tests for `SessionService` (S1.2.3): lifecycle, expiry, rotation and reuse detection."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from src.models.auth import SessionRecord, UserRecord
from src.services.session_service import (
    InvalidSessionError,
    SessionService,
    TokenReuseError,
    hash_token,
)

ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(days=30)
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FakeSessions:
    """In-memory `SessionRepository`."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, SessionRecord] = {}

    async def add(self, **values: object) -> SessionRecord:
        record = SessionRecord(
            id=uuid.uuid4(),
            previous_refresh_token_hash=None,
            revoked_at=None,
            created_at=START,
            **values,  # type: ignore[arg-type]
        )
        self.rows[record.id] = record
        return record

    def _find(self, **match: str) -> SessionRecord | None:
        return next((r for r in self.rows.values() if all(getattr(r, k) == v for k, v in match.items())), None)

    async def get_by_access_hash(self, h: str) -> SessionRecord | None:
        return self._find(access_token_hash=h)

    async def get_by_refresh_hash(self, h: str, *, for_update: bool = False) -> SessionRecord | None:
        return self._find(refresh_token_hash=h)

    async def get_by_previous_refresh_hash(self, h: str) -> SessionRecord | None:
        return self._find(previous_refresh_token_hash=h)

    async def rotate(self, session_id: uuid.UUID, *, access_hash: str, refresh_hash: str,
                     access_expires_at: datetime, refresh_expires_at: datetime) -> SessionRecord:
        old = self.rows[session_id]
        new = old.model_copy(update={
            "previous_refresh_token_hash": old.refresh_token_hash,
            "access_token_hash": access_hash,
            "refresh_token_hash": refresh_hash,
            "access_expires_at": access_expires_at,
            "refresh_expires_at": refresh_expires_at,
        })
        self.rows[session_id] = new
        return new

    async def revoke(self, session_id: uuid.UUID, at: datetime) -> None:
        row = self.rows[session_id]
        if row.revoked_at is None:
            self.rows[session_id] = row.model_copy(update={"revoked_at": at})


class FakeUsers:
    def __init__(self) -> None:
        self.user = UserRecord(
            id=uuid.uuid4(), email="ada@example.com", password_hash="h", tier="free", created_at=START
        )

    async def get(self, user_id: uuid.UUID) -> UserRecord | None:
        return self.user if user_id == self.user.id else None


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


class Commits:
    calls = 0

    async def __call__(self) -> None:
        self.calls += 1


@pytest.fixture
def parts() -> tuple[SessionService, FakeSessions, FakeUsers, Clock, Commits]:
    sessions, users, clock, commits = FakeSessions(), FakeUsers(), Clock(), Commits()
    service = SessionService(sessions, users, commits, ACCESS_TTL, REFRESH_TTL, clock)  # type: ignore[arg-type]
    return service, sessions, users, clock, commits


async def test_issue_then_authenticate_round_trips(parts) -> None:
    service, _, users, _, _ = parts

    tokens = await service.issue(users.user.id)
    user = await service.authenticate(tokens.access_token.get_secret_value())

    assert user.id == users.user.id
    assert tokens.access_expires_at == START + ACCESS_TTL
    assert tokens.refresh_expires_at == START + REFRESH_TTL


async def test_only_hashes_are_stored(parts) -> None:
    service, sessions, users, _, _ = parts

    tokens = await service.issue(users.user.id)

    stored = next(iter(sessions.rows.values()))
    assert stored.access_token_hash == hash_token(tokens.access_token.get_secret_value())
    assert tokens.access_token.get_secret_value() not in stored.model_dump_json()
    assert tokens.refresh_token.get_secret_value() not in stored.model_dump_json()


async def test_issued_tokens_are_unique_per_session(parts) -> None:
    service, _, users, _, _ = parts

    a, b = await service.issue(users.user.id), await service.issue(users.user.id)

    assert a.access_token != b.access_token and a.csrf_token != b.csrf_token


async def test_unknown_access_token_is_rejected(parts) -> None:
    service, *_ = parts

    with pytest.raises(InvalidSessionError):
        await service.authenticate("nope")


async def test_access_token_expires(parts) -> None:
    service, _, users, clock, _ = parts
    tokens = await service.issue(users.user.id)

    clock.advance(ACCESS_TTL)

    with pytest.raises(InvalidSessionError):
        await service.authenticate(tokens.access_token.get_secret_value())


async def test_refresh_rotates_both_tokens_and_the_old_ones_stop_working(parts) -> None:
    service, _, users, _, _ = parts
    old = await service.issue(users.user.id)

    new = await service.refresh(old.refresh_token.get_secret_value())

    assert new.refresh_token != old.refresh_token and new.access_token != old.access_token
    await service.authenticate(new.access_token.get_secret_value())
    with pytest.raises(InvalidSessionError):
        await service.authenticate(old.access_token.get_secret_value())


async def test_reusing_a_rotated_refresh_token_revokes_the_whole_session(parts) -> None:
    """Theft response: even the legitimate holder's newest tokens must die."""
    service, _, users, _, commits = parts
    old = await service.issue(users.user.id)
    new = await service.refresh(old.refresh_token.get_secret_value())
    commits.calls = 0

    with pytest.raises(TokenReuseError):
        await service.refresh(old.refresh_token.get_secret_value())

    assert commits.calls == 1, "the revocation must be committed despite the exception"
    with pytest.raises(InvalidSessionError):
        await service.authenticate(new.access_token.get_secret_value())
    with pytest.raises(InvalidSessionError):
        await service.refresh(new.refresh_token.get_secret_value())


async def test_refresh_with_an_unknown_token_is_rejected_without_revoking_anything(parts) -> None:
    service, sessions, users, _, _ = parts
    tokens = await service.issue(users.user.id)

    with pytest.raises(InvalidSessionError) as exc_info:
        await service.refresh("never-issued")

    assert not isinstance(exc_info.value, TokenReuseError)
    await service.authenticate(tokens.access_token.get_secret_value())


async def test_refresh_token_expires(parts) -> None:
    service, _, users, clock, _ = parts
    tokens = await service.issue(users.user.id)

    clock.advance(REFRESH_TTL)

    with pytest.raises(InvalidSessionError):
        await service.refresh(tokens.refresh_token.get_secret_value())


async def test_sliding_refresh_extends_the_session(parts) -> None:
    service, _, users, clock, _ = parts
    tokens = await service.issue(users.user.id)
    clock.advance(timedelta(days=20))

    renewed = await service.refresh(tokens.refresh_token.get_secret_value())

    assert renewed.refresh_expires_at == START + timedelta(days=20) + REFRESH_TTL


async def test_revoke_by_access_token_invalidates_both_tokens(parts) -> None:
    service, _, users, _, _ = parts
    tokens = await service.issue(users.user.id)

    await service.revoke(tokens.access_token.get_secret_value())

    with pytest.raises(InvalidSessionError):
        await service.authenticate(tokens.access_token.get_secret_value())
    with pytest.raises(InvalidSessionError):
        await service.refresh(tokens.refresh_token.get_secret_value())


async def test_revoke_by_refresh_token_alone_works(parts) -> None:
    """Logout after the access cookie has expired must still end the session."""
    service, _, users, _, _ = parts
    tokens = await service.issue(users.user.id)

    await service.revoke(None, tokens.refresh_token.get_secret_value())

    with pytest.raises(InvalidSessionError):
        await service.refresh(tokens.refresh_token.get_secret_value())


async def test_revoke_is_silent_for_unknown_tokens(parts) -> None:
    service, _, _, _, commits = parts

    await service.revoke("unknown", None)

    assert commits.calls == 0


async def test_revoking_one_session_leaves_another_alone(parts) -> None:
    service, _, users, _, _ = parts
    phone, laptop = await service.issue(users.user.id), await service.issue(users.user.id)

    await service.revoke(phone.access_token.get_secret_value())

    await service.authenticate(laptop.access_token.get_secret_value())
