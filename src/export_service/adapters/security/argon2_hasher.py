"""Password hashing with argon2id (argon2-cffi's defaults)."""

from argon2 import PasswordHasher as _Argon2
from argon2.exceptions import InvalidHashError, VerificationError


class Argon2PasswordHasher:
    def __init__(self, **cost) -> None:
        """cost: argon2-cffi's time_cost, memory_cost, parallelism. Leave empty in production."""
        self._argon2 = _Argon2(**cost)

    def hash(self, password: str) -> str:
        return self._argon2.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._argon2.verify(password_hash, password)
        except (VerificationError, InvalidHashError):
            return False
