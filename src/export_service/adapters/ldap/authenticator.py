"""Checks a password against LDAP with ldap3, and reads the person's display name and email.

Two ways in, chosen by configuration:
- direct bind: the person's DN is built from LDAP_USER_DN_TEMPLATE;
- search, then bind: a service account finds the person's DN with LDAP_USER_FILTER, then the
  password is checked by binding as that DN.

LDAP groups are never read: LDAP says who someone is, the app decides what they may do.
"""

import logging
import ssl
import time
from dataclasses import dataclass

from ldap3 import BASE, NONE, SUBTREE, SYNC, Connection, Server, Tls
from ldap3.core.exceptions import LDAPCommunicationError, LDAPException
from ldap3.utils.conv import escape_filter_chars
from ldap3.utils.dn import escape_rdn

from export_service.ports.directory import DirectoryPerson, DirectoryUnavailable

logger = logging.getLogger(__name__)

_DISPLAY_NAME = "displayName"
_EMAIL = "mail"
_INVALID_CREDENTIALS = "invalidCredentials"


@dataclass(frozen=True)
class LdapConfig:
    url: str
    use_ssl: bool = False
    timeout_seconds: float = 10
    user_dn_template: str | None = None
    bind_dn: str | None = None
    bind_password: str | None = None
    base_dn: str | None = None
    user_filter: str = "(sAMAccountName={username})"
    # Extra CA certificates (PEM) to trust for LDAPS, besides the Windows certificate store.
    ca_certs_file: str | None = None


class LdapAuthenticator:
    def __init__(
        self,
        config: LdapConfig,
        server: Server | None = None,
        client_strategy: str = SYNC,
        connect_attempts: int = 3,
        backoff_seconds: float = 0.5,
    ) -> None:
        self._config = config
        self._server = server or Server(
            config.url,
            use_ssl=config.use_ssl or config.url.lower().startswith("ldaps://"),
            connect_timeout=config.timeout_seconds,
            get_info=NONE,
            # People's passwords go over this connection: the server must prove who it is.
            # ldap3's own default is to accept any certificate.
            tls=Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=config.ca_certs_file),
        )
        self._strategy = client_strategy
        self._connect_attempts = max(1, connect_attempts)
        self._backoff_seconds = backoff_seconds

    def authenticate(self, username: str, password: str) -> DirectoryPerson | None:
        username = username.strip()
        # An empty password would be an "unauthenticated bind", which many servers accept.
        if not username or not password:
            return None

        if self._config.user_dn_template:
            dn = self._config.user_dn_template.format(username=escape_rdn(username))
            attributes = None
        else:
            found = self._find(username)
            if found is None:
                return None
            dn, attributes = found

        connection = self._bind(dn, password)
        if connection is None:
            return None
        try:
            if attributes is None:
                attributes = self._read_own_entry(connection, dn)
        finally:
            connection.unbind()
        return DirectoryPerson(
            username=username,
            display_name=_first(attributes, _DISPLAY_NAME),
            email=_first(attributes, _EMAIL),
        )

    def check(self) -> None:
        """Readiness: the server accepts a connection. Nobody logs in."""
        connection = Connection(self._server, client_strategy=self._strategy,
                                receive_timeout=self._config.timeout_seconds, raise_exceptions=False)
        try:
            connection.open()
        except LDAPException as error:
            raise DirectoryUnavailable(f"LDAP server can't be reached: {error}") from error
        finally:
            connection.unbind()

    def _find(self, username: str) -> tuple[str, dict] | None:
        """The DN and attributes of the one entry that matches the username, using the service account."""
        service = self._bind(self._config.bind_dn or "", self._config.bind_password or "")
        if service is None:
            raise DirectoryUnavailable("The LDAP service account (LDAP_BIND_DN) could not log in.")
        try:
            search_filter = self._config.user_filter.format(username=escape_filter_chars(username))
            service.search(
                self._config.base_dn or "",
                search_filter,
                SUBTREE,
                attributes=[_DISPLAY_NAME, _EMAIL],
                size_limit=2,
            )
            entries = _entries(service)
        except LDAPException as error:
            raise DirectoryUnavailable(f"LDAP search failed: {error}") from error
        finally:
            service.unbind()
        if len(entries) != 1:
            if len(entries) > 1:
                logger.warning("LDAP user filter matched more than one entry", extra={"username": username})
            return None
        return entries[0]["dn"], entries[0]["attributes"]

    def _read_own_entry(self, connection: Connection, dn: str) -> dict:
        try:
            connection.search(dn, "(objectClass=*)", BASE, attributes=[_DISPLAY_NAME, _EMAIL])
        except LDAPException:
            return {}
        entries = _entries(connection)
        return entries[0]["attributes"] if entries else {}

    def _bind(self, dn: str, password: str) -> Connection | None:
        """A connection bound as dn, or None if the credentials are wrong."""
        if not dn or not password:
            return None
        for attempt in range(1, self._connect_attempts + 1):
            connection = Connection(
                self._server,
                user=dn,
                password=password,
                client_strategy=self._strategy,
                receive_timeout=self._config.timeout_seconds,
                raise_exceptions=False,
            )
            try:
                if connection.bind():
                    return connection
            except LDAPCommunicationError as error:
                if attempt == self._connect_attempts:
                    raise DirectoryUnavailable(f"LDAP server can't be reached: {error}") from error
                time.sleep(self._backoff_seconds * 2 ** (attempt - 1))
                continue
            except LDAPException as error:
                raise DirectoryUnavailable(f"LDAP bind failed: {error}") from error
            description = (connection.result or {}).get("description")
            if description != _INVALID_CREDENTIALS:
                logger.warning("LDAP bind refused", extra={"ldap_result": description})
            return None
        return None


def _entries(connection: Connection) -> list[dict]:
    return [item for item in (connection.response or []) if item.get("type") == "searchResEntry"]


def _first(attributes: dict, name: str) -> str | None:
    value = attributes.get(name)
    if isinstance(value, list):
        value = value[0] if value else None
    return str(value) if value else None
