from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class DirectoryPerson:
    """Who LDAP says someone is. LDAP decides identity only; the Role comes from the app."""

    username: str
    display_name: str | None
    email: str | None


class DirectoryUnavailable(RuntimeError):
    """The directory couldn't be asked: it is down, unreachable, or the service account can't bind."""


class Authenticator(Protocol):
    def authenticate(self, username: str, password: str) -> DirectoryPerson | None:
        """The person for these credentials, or None if they are wrong.

        Raises DirectoryUnavailable when the directory can't answer at all.
        """
        ...
