"""Account deletion (S6.1.1): re-authentication, order of operations and what is refused."""

import uuid
from datetime import datetime, timezone

import pytest
from pydantic import SecretStr

from src.models.auth import UserRecord
from src.services.account_service import AccountService
from src.services.auth_service import InvalidCredentialsError

ADA = uuid.uuid4()
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Hasher:
    def verify(self, password_hash: str, password: str) -> bool:
        return password_hash == f"hash:{password}"


class Users:
    def __init__(self, user: UserRecord | None) -> None:
        self.user, self.deleted, self.calls = user, [], []

    async def get(self, user_id):  # noqa: ANN001, ANN201
        return self.user

    async def delete(self, user_id):  # noqa: ANN001, ANN201
        self.calls.append("delete_user")
        self.deleted.append(user_id)
        return True


class Billing:
    def __init__(self, calls: list) -> None:
        self.calls = calls

    async def end_for_account_deletion(self, user_id):  # noqa: ANN001, ANN201
        self.calls.append("end_billing")


class Export:
    async def build(self, user_id):  # noqa: ANN001, ANN201
        return {"exported": str(user_id)}


def user(password_hash: str | None = "hash:correct horse battery", email: str = "ada@example.com") -> UserRecord:
    return UserRecord(id=ADA, email=email, password_hash=password_hash, google_sub=None, tier="free", created_at=NOW)


def build(u: UserRecord | None):  # noqa: ANN201
    users = Users(u)
    committed = {"n": 0}

    async def commit() -> None:
        users.calls.append("commit")
        committed["n"] += 1

    service = AccountService(users, Hasher(), Billing(users.calls), Export(), commit)  # type: ignore[arg-type]
    return service, users


async def test_the_right_password_stops_billing_then_deletes_then_commits_in_that_order() -> None:
    service, users = build(user())

    await service.delete(ADA, password=SecretStr("correct horse battery"), confirm_email=None)

    assert users.calls == ["end_billing", "delete_user", "commit"]
    assert users.deleted == [ADA]


@pytest.mark.parametrize("password", [None, SecretStr(""), SecretStr("wrong password"), SecretStr("Correct horse battery")])
async def test_a_wrong_or_missing_password_changes_nothing(password: SecretStr | None) -> None:
    service, users = build(user())

    with pytest.raises(InvalidCredentialsError):
        await service.delete(ADA, password=password, confirm_email="ada@example.com")

    assert users.calls == [] and users.deleted == [], "not even billing is touched"


async def test_an_email_alone_is_not_enough_for_an_account_that_has_a_password() -> None:
    service, users = build(user())

    with pytest.raises(InvalidCredentialsError):
        await service.delete(ADA, password=None, confirm_email="ada@example.com")

    assert users.deleted == []


async def test_a_google_only_account_confirms_by_typing_its_own_email() -> None:
    service, users = build(user(password_hash=None))

    await service.delete(ADA, password=None, confirm_email="  ADA@example.com ")

    assert users.deleted == [ADA]


@pytest.mark.parametrize("confirm", [None, "", "someone-else@example.com"])
async def test_a_google_only_account_with_the_wrong_email_is_refused(confirm: str | None) -> None:
    service, users = build(user(password_hash=None))

    with pytest.raises(InvalidCredentialsError):
        await service.delete(ADA, password=None, confirm_email=confirm)

    assert users.deleted == []


async def test_a_user_that_no_longer_exists_is_refused_not_crashed_on() -> None:
    service, users = build(None)

    with pytest.raises(InvalidCredentialsError):
        await service.delete(ADA, password=SecretStr("x"), confirm_email=None)


# --- the export requires the same proof as deleting (S6.1.2) -------------------------------------------------------


async def test_the_export_is_built_only_after_the_password_is_checked() -> None:
    service, users = build(user())

    data = await service.export(ADA, password=SecretStr("correct horse battery"), confirm_email=None)

    assert data == {"exported": str(ADA)} and users.deleted == [], "exporting never deletes"


@pytest.mark.parametrize("password", [None, SecretStr(""), SecretStr("wrong")])
async def test_a_wrong_password_gets_no_export(password: SecretStr | None) -> None:
    service, _ = build(user())

    with pytest.raises(InvalidCredentialsError):
        await service.export(ADA, password=password, confirm_email="ada@example.com")
