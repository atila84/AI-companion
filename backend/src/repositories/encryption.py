"""Encryption at rest for chat content (SPEC.md §7).

Chat content is encrypted by the application before it reaches Postgres, so a
database dump, a leaked backup or a read-only SQL account yields ciphertext.
This is protection of data *at rest*: the running application, and anyone with
the key, can still read it, and the key must never live in the same place as
the database.

Fernet (AES-128-CBC + HMAC-SHA256, authenticated) via `MultiFernet`, which
makes key rotation a config change: put the new key first. It encrypts with
the first key and tries every key to decrypt, so old rows stay readable until
they are re-encrypted.
"""

from typing import Protocol

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


class DecryptionError(Exception):
    """Raised when stored ciphertext cannot be decrypted (wrong key or corrupted data)."""


class ContentCipher(Protocol):
    """Encrypts and decrypts strings for storage."""

    def encrypt(self, plaintext: str) -> str:
        """Return the ciphertext as an ASCII string."""
        ...

    def decrypt(self, ciphertext: str) -> str:
        """Return the original text.

        Raises:
            DecryptionError: Wrong key, or the data was altered.
        """
        ...


class FernetCipher:
    """`ContentCipher` over one or more Fernet keys."""

    def __init__(self, keys: list[str]) -> None:
        """Initialize the cipher.

        Args:
            keys: Fernet keys, newest first. The first encrypts; all decrypt.

        Raises:
            ValueError: No keys, or a key is not a valid Fernet key.
        """
        if not keys:
            raise ValueError("At least one encryption key is required")
        try:
            self._fernet = MultiFernet([Fernet(key.encode("ascii")) for key in keys])
        except (ValueError, UnicodeEncodeError) as exc:
            raise ValueError(
                "Invalid message encryption key: expected a urlsafe-base64 32-byte Fernet key. "
                "Generate one with: python -c 'from cryptography.fernet import Fernet; "
                "print(Fernet.generate_key().decode())'"
            ) from exc

    def encrypt(self, plaintext: str) -> str:
        """Encrypt text with the newest key."""
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        """Decrypt text with whichever configured key produced it."""
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise DecryptionError(
                "Could not decrypt stored chat content: the key is wrong or has been rotated out, "
                "or the data was modified"
            ) from exc
