"""Password hashing behind a small seam.

Services depend on the `PasswordHasher` protocol, so the algorithm can change
(or be faked in tests, where real Argon2 is deliberately slow) without touching
`AuthService`.
"""

from typing import Protocol

from argon2 import PasswordHasher as _Argon2
from argon2.exceptions import InvalidHashError, VerificationError


class PasswordHasher(Protocol):
    """Hash and verify passwords. Both calls are CPU-bound and synchronous."""

    def hash(self, password: str) -> str:
        """Return a salted hash of `password`."""
        ...

    def verify(self, password_hash: str, password: str) -> bool:
        """Return whether `password` matches `password_hash`."""
        ...

    def burn(self, password: str) -> None:
        """Spend the time a real verification takes, then discard the result.

        Lets login take equally long for unknown emails, so response time does
        not reveal which emails have accounts.
        """
        ...


class Argon2PasswordHasher:
    """Argon2id with the library's current recommended parameters.

    Salt and parameters are embedded in the output string, so they can be
    tuned later without a migration.
    """

    def __init__(self) -> None:
        """Create a hasher using `argon2-cffi` defaults (Argon2id)."""
        self._argon2 = _Argon2()
        # Computed once so `burn` costs one verification, not hash + verify.
        self._decoy_hash = self._argon2.hash("decoy-password-never-matches")

    def hash(self, password: str) -> str:
        """Hash a password.

        Args:
            password: Plaintext password.

        Returns:
            An encoded Argon2id hash.
        """
        return self._argon2.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        """Check a password against a stored hash.

        Args:
            password_hash: Encoded hash from `hash`.
            password: Plaintext candidate.

        Returns:
            `True` on a match; `False` on a mismatch or a malformed hash.
        """
        try:
            return self._argon2.verify(password_hash, password)
        except (VerificationError, InvalidHashError):
            return False

    def burn(self, password: str) -> None:
        """Verify against a decoy hash to consume realistic CPU time.

        Args:
            password: The submitted password (its value is irrelevant).
        """
        self.verify(self._decoy_hash, password)
