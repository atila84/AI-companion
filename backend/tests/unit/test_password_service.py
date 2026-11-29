"""Forgotten and changed passwords (S6.2.1, S6.2.2): the rules that keep a reset link from becoming a back door."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from src.config import Settings
from src.models.auth import UserRecord
from src.services.auth_service import InvalidCredentialsError
from src.services.email.mailer import ConsoleMailer, EmailError
from src.services.password_service import InvalidResetTokenError, PasswordService
from src.services.session_service import hash_token
from tests.conftest import TEST_ENCRYPTION_KEY

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
ADA = uuid.uuid4()
OLD, NEW = "correct horse battery", "a brand new passphrase"


def settings(**over: object) -> Settings:
    base = dict(anthropic_api_key="x", database_url="postgresql+asyncpg://localhost/x",
                message_encryption_keys=TEST_ENCRYPTION_KEY, frontend_base_url="https://app.example.com/")
    return Settings(_env_file=None, **(base | over))  # type: ignore[arg-type]


class Hasher:
    def hash(self, password: str) -> str:
        return f"hash:{password}"

    def verify(self, password_hash: str, password: str) -> bool:
        return password_hash == f"hash:{password}"


class Users:
    def __init__(self, user: UserRecord | None) -> None:
        self.user = user

    async def get_by_email(self, email: str):  # noqa: ANN201
        return self.user if self.user and self.user.email == email else None

    async def get(self, user_id):  # noqa: ANN001, ANN201
        return self.user

    async def set_password_hash(self, user_id, digest):  # noqa: ANN001, ANN201
        self.user = self.user.model_copy(update={"password_hash": digest})  # type: ignore[union-attr]


class Resets:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    async def create(self, user_id, token_hash, expires_at):  # noqa: ANN001, ANN201
        self.rows.append({"user": user_id, "hash": token_hash, "expires": expires_at, "used": None, "created": NOW})

    async def invalidate_unused(self, user_id, now):  # noqa: ANN001, ANN201
        for r in self.rows:
            if r["user"] == user_id and r["used"] is None:
                r["used"] = now

    async def count_since(self, user_id, since):  # noqa: ANN001, ANN201
        return sum(1 for r in self.rows if r["user"] == user_id and r["created"] >= since)

    async def consume(self, token_hash, now):  # noqa: ANN001, ANN201
        for r in self.rows:
            if r["hash"] == token_hash and r["used"] is None and r["expires"] > now:
                r["used"] = now
                return r["user"]
        return None


class Sessions:
    def __init__(self) -> None:
        self.revoked: list[tuple[uuid.UUID, object]] = []
        self.session_id = uuid.uuid4()

    async def revoke_all_for_user(self, user_id, at, *, except_id=None):  # noqa: ANN001, ANN201
        self.revoked.append((user_id, except_id))
        return 2

    async def get_by_access_hash(self, digest):  # noqa: ANN001, ANN201
        class S:
            id = self.session_id
        return S() if digest == hash_token("my-access-token") else None


class Clock:
    t = NOW

    def __call__(self) -> datetime:
        return self.t


def user(password_hash: str | None = f"hash:{OLD}") -> UserRecord:
    return UserRecord(id=ADA, email="ada@example.com", password_hash=password_hash, google_sub=None, tier="free", created_at=NOW)


_ALL_PENDING: list = []


@pytest.fixture(autouse=True)
def _close_unawaited_emails():  # noqa: ANN202
    """A test that does not care about the queued email must not leave an un-awaited coroutine behind."""
    yield
    for coro in _ALL_PENDING:
        coro.close()
    _ALL_PENDING.clear()


def build(u: UserRecord | None = None, **over: object):  # noqa: ANN201
    users, resets, sessions, mailer, clock = Users(u if u is not None else user()), Resets(), Sessions(), ConsoleMailer(), Clock()
    clock.t = NOW
    pending: list = []
    committed = {"n": 0}

    async def commit() -> None:
        committed["n"] += 1

    service = PasswordService(
        users, resets, sessions, Hasher(), mailer, settings(**over), commit, now=clock,  # type: ignore[arg-type]
        spawn=lambda coro, name: (pending.append(coro), _ALL_PENDING.append(coro)),
    )
    service.pending, service.users, service.resets, service.sessions, service.mailer, service.clock = (  # type: ignore[attr-defined]
        pending, users, resets, sessions, mailer, clock,
    )
    return service


async def flush(service: PasswordService) -> None:
    """Run the background email sends, as the event loop would after the response."""
    for coro in service.pending:  # type: ignore[attr-defined]
        await coro
    service.pending.clear()  # type: ignore[attr-defined]


def token_from(service: PasswordService) -> str:
    body = service.mailer.sent[-1][2]  # type: ignore[attr-defined]
    return body.split("reset_token=")[1].split()[0]


# --- forgot password ------------------------------------------------------------------------------------------------


async def test_a_reset_email_carries_a_link_to_the_app_with_a_token() -> None:
    service = build()

    await service.request_reset("Ada@Example.com ")
    await flush(service)

    [(to, subject, body)] = service.mailer.sent  # type: ignore[attr-defined]
    assert to == "ada@example.com" and "Reset" in subject
    assert "https://app.example.com/?reset_token=" in body and "60 minutes" in body and "works once" in body


async def test_only_a_hash_of_the_token_is_stored_never_the_token() -> None:
    service = build()
    await service.request_reset("ada@example.com")
    await flush(service)

    token = token_from(service)
    [row] = service.resets.rows  # type: ignore[attr-defined]

    assert row["hash"] == hash_token(token) and token not in row["hash"] and len(token) >= 40
    assert token not in repr(service.resets.rows)  # type: ignore[attr-defined]


async def test_an_unknown_address_does_the_same_visible_nothing() -> None:
    service = build()

    await service.request_reset("nobody@example.com")
    await flush(service)

    assert service.mailer.sent == [] and service.resets.rows == []  # type: ignore[attr-defined]


async def test_a_google_only_account_is_told_so_and_is_never_given_a_link() -> None:
    service = build(user(password_hash=None))

    await service.request_reset("ada@example.com")
    await flush(service)

    [(_, subject, body)] = service.mailer.sent  # type: ignore[attr-defined]
    assert "Google" in body and "reset_token" not in body and service.resets.rows == []  # type: ignore[attr-defined]


async def test_the_email_is_sent_after_the_response_not_during_it() -> None:
    """So how long the request takes does not reveal whether the address has an account."""
    service = build()

    await service.request_reset("ada@example.com")

    assert service.mailer.sent == [], "nothing sent yet: it is queued"  # type: ignore[attr-defined]
    assert len(service.pending) == 1  # type: ignore[attr-defined]
    await flush(service)


async def test_a_newer_link_replaces_the_older_one() -> None:
    service = build()
    await service.request_reset("ada@example.com")
    await flush(service)
    first = token_from(service)
    await service.request_reset("ada@example.com")
    await flush(service)
    second = token_from(service)

    with pytest.raises(InvalidResetTokenError):
        await service.reset(first, SecretStr(NEW))
    await service.reset(second, SecretStr(NEW))


async def test_a_mailbox_cannot_be_flooded() -> None:
    service = build(password_reset_max_per_hour=3)

    for _ in range(6):
        await service.request_reset("ada@example.com")
    await flush(service)

    assert len(service.mailer.sent) == 3  # type: ignore[attr-defined]


async def test_a_mail_failure_never_surfaces_as_an_error(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    service = build()

    async def broken(to: str, subject: str, body: str) -> None:
        raise EmailError("SMTPServerDisconnected")

    service._mailer.send = broken  # type: ignore[method-assign]
    with caplog.at_level(logging.ERROR):
        await service.request_reset("ada@example.com")
        await flush(service)

    assert any("account email not sent" in r.getMessage() for r in caplog.records)


# --- using the link -----------------------------------------------------------------------------------------------------


async def issue(service: PasswordService) -> str:
    await service.request_reset("ada@example.com")
    await flush(service)
    return token_from(service)


async def test_a_valid_link_sets_the_new_password_ends_every_session_and_announces_it() -> None:
    service = build()
    token = await issue(service)
    service.mailer.sent.clear()  # type: ignore[attr-defined]

    await service.reset(token, SecretStr(NEW))
    await flush(service)

    assert service.users.user.password_hash == f"hash:{NEW}"  # type: ignore[attr-defined]
    assert service.sessions.revoked == [(ADA, None)], "all of them: nothing is kept, the person signs in again"  # type: ignore[attr-defined]
    [(_, subject, _)] = service.mailer.sent  # type: ignore[attr-defined]
    assert "was changed" in subject


async def test_a_link_works_exactly_once() -> None:
    service = build()
    token = await issue(service)

    await service.reset(token, SecretStr(NEW))
    with pytest.raises(InvalidResetTokenError):
        await service.reset(token, SecretStr("another passphrase here"))

    assert service.users.user.password_hash == f"hash:{NEW}"  # type: ignore[attr-defined]


async def test_a_link_expires() -> None:
    service = build(password_reset_ttl_minutes=60)
    token = await issue(service)

    service.clock.t = NOW + timedelta(minutes=61)  # type: ignore[attr-defined]

    with pytest.raises(InvalidResetTokenError):
        await service.reset(token, SecretStr(NEW))
    assert service.users.user.password_hash == f"hash:{OLD}"  # type: ignore[attr-defined]


@pytest.mark.parametrize("token", ["", "x" * 40, "not-a-real-token-at-all-but-long-enough"])
async def test_a_made_up_token_changes_nothing(token: str) -> None:
    service = build()
    await issue(service)

    with pytest.raises(InvalidResetTokenError):
        await service.reset(token, SecretStr(NEW))

    assert service.users.user.password_hash == f"hash:{OLD}" and service.sessions.revoked == []  # type: ignore[attr-defined]


async def test_a_wrong_link_and_an_expired_one_look_the_same() -> None:
    service = build()
    token = await issue(service)
    service.clock.t = NOW + timedelta(days=1)  # type: ignore[attr-defined]
    errors = []
    for t in (token, "x" * 40):
        try:
            await service.reset(t, SecretStr(NEW))
        except InvalidResetTokenError as exc:
            errors.append(type(exc))
    assert errors == [InvalidResetTokenError, InvalidResetTokenError]


# --- change password / sign out everywhere -----------------------------------------------------------------------------


async def test_changing_the_password_keeps_this_session_and_ends_the_others() -> None:
    service = build()

    await service.change(ADA, SecretStr(OLD), SecretStr(NEW), access_token="my-access-token")
    await flush(service)

    assert service.users.user.password_hash == f"hash:{NEW}"  # type: ignore[attr-defined]
    assert service.sessions.revoked == [(ADA, service.sessions.session_id)]  # type: ignore[attr-defined]
    assert "was changed" in service.mailer.sent[0][1]  # type: ignore[attr-defined]


@pytest.mark.parametrize("current", ["", "wrong", "Correct horse battery"])
async def test_a_wrong_current_password_changes_nothing(current: str) -> None:
    service = build()

    with pytest.raises(InvalidCredentialsError):
        await service.change(ADA, SecretStr(current or " "), SecretStr(NEW), access_token="my-access-token")

    assert service.users.user.password_hash == f"hash:{OLD}" and service.sessions.revoked == []  # type: ignore[attr-defined]


async def test_an_account_with_no_password_cannot_use_change_password() -> None:
    service = build(user(password_hash=None))

    with pytest.raises(InvalidCredentialsError):
        await service.change(ADA, SecretStr("anything"), SecretStr(NEW), access_token="my-access-token")


async def test_signing_out_everywhere_ends_every_session_including_this_one() -> None:
    service = build()

    assert await service.sign_out_everywhere(ADA) == 2
    assert service.sessions.revoked == [(ADA, None)]  # type: ignore[attr-defined]
