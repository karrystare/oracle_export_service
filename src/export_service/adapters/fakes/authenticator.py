"""A stand-in for LDAP, for tests and demo mode (AUTH_BACKEND=fake)."""

from export_service.ports.directory import DirectoryPerson, DirectoryUnavailable


class FakeAuthenticator:
    def __init__(
        self,
        people: dict[str, tuple[str, str | None, str | None]] | None = None,
        any_password: str | None = None,
    ) -> None:
        """people: username -> (password, display name, email).

        any_password: if set, any username logs in with this password (demo mode).
        """
        self._people = {username.lower(): entry for username, entry in (people or {}).items()}
        self._any_password = any_password
        self.unavailable = False

    def authenticate(self, username: str, password: str) -> DirectoryPerson | None:
        if self.unavailable:
            raise DirectoryUnavailable("The fake directory is switched off.")
        username = username.strip()
        if not username or not password:
            return None
        known = self._people.get(username.lower())
        if known is not None:
            expected, display_name, email = known
            return DirectoryPerson(username, display_name, email) if password == expected else None
        if self._any_password is not None and password == self._any_password:
            return DirectoryPerson(username, None, None)
        return None
