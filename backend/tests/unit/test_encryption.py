"""Unit tests for encryption at rest and its fail-fast configuration (S1.3.3)."""

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr, ValidationError

from src.config import Settings, split_keys
from src.repositories.encryption import DecryptionError, FernetCipher


def _key() -> str:
    return Fernet.generate_key().decode()


def test_round_trip_including_unicode_and_empty() -> None:
    cipher = FernetCipher([_key()])

    for text in ["hello", "", "héllo 🌙 日本語", "multi\nline\ttext"]:
        assert cipher.decrypt(cipher.encrypt(text)) == text


def test_ciphertext_does_not_contain_the_plaintext() -> None:
    secret = "my very private message"

    assert secret not in FernetCipher([_key()]).encrypt(secret)


def test_encrypting_twice_gives_different_ciphertext() -> None:
    """A fresh IV per message: equal messages must not be recognisable in the database."""
    cipher = FernetCipher([_key()])

    assert cipher.encrypt("same") != cipher.encrypt("same")


def test_the_wrong_key_cannot_decrypt() -> None:
    token = FernetCipher([_key()]).encrypt("secret")

    with pytest.raises(DecryptionError, match="key is wrong"):
        FernetCipher([_key()]).decrypt(token)


def test_tampered_ciphertext_is_rejected() -> None:
    cipher = FernetCipher([_key()])
    token = cipher.encrypt("secret")
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")

    with pytest.raises(DecryptionError):
        cipher.decrypt(tampered)


def test_garbage_is_rejected_not_crashed_on() -> None:
    with pytest.raises(DecryptionError):
        FernetCipher([_key()]).decrypt("not even base64 !!")


def test_key_rotation_new_key_first_keeps_old_data_readable() -> None:
    old, new = _key(), _key()
    stored_under_old = FernetCipher([old]).encrypt("written before rotation")

    rotated = FernetCipher([new, old])

    assert rotated.decrypt(stored_under_old) == "written before rotation"
    written_now = rotated.encrypt("written after")
    assert FernetCipher([new]).decrypt(written_now) == "written after", "new data uses the new key"
    with pytest.raises(DecryptionError):
        FernetCipher([old]).decrypt(written_now)


def test_dropping_the_old_key_makes_old_data_unreadable() -> None:
    old, new = _key(), _key()
    stored = FernetCipher([old]).encrypt("x")

    with pytest.raises(DecryptionError):
        FernetCipher([new]).decrypt(stored)


@pytest.mark.parametrize("bad", ["", "short", "not-a-fernet-key", "a" * 44])
def test_invalid_keys_are_rejected_with_a_helpful_message(bad: str) -> None:
    with pytest.raises(ValueError, match="Fernet.generate_key"):
        FernetCipher([bad])


def test_no_keys_is_rejected() -> None:
    with pytest.raises(ValueError):
        FernetCipher([])


def test_split_keys_tolerates_spaces_and_blank_entries() -> None:
    a, b = _key(), _key()

    assert split_keys(SecretStr(f" {a} , ,{b},")) == [a, b]


# --- Settings fail fast -----------------------------------------------------------


def _settings(**overrides: object) -> Settings:
    base = {"anthropic_api_key": "x", "database_url": "postgresql+asyncpg://localhost/x"}
    return Settings(_env_file=None, **(base | overrides))  # type: ignore[arg-type]


def test_startup_fails_without_an_encryption_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing key must stop startup, never silently fall back to plaintext."""
    monkeypatch.delenv("MESSAGE_ENCRYPTION_KEYS", raising=False)

    with pytest.raises(ValidationError, match="message_encryption_keys"):
        _settings()


def test_startup_fails_with_a_malformed_key() -> None:
    with pytest.raises(ValidationError, match="Fernet"):
        _settings(message_encryption_keys="definitely-not-a-key")


def test_startup_accepts_several_keys_for_rotation() -> None:
    settings = _settings(message_encryption_keys=f"{_key()},{_key()}")

    assert len(split_keys(settings.message_encryption_keys)) == 2


def test_the_key_never_appears_in_repr_or_dumps() -> None:
    key = _key()
    settings = _settings(message_encryption_keys=key)

    assert key not in repr(settings)
    assert key not in settings.model_dump_json()
