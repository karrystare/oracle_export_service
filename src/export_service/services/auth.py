"""Logging in, the Local Admin, Access Requests, and which Account a session belongs to."""

import secrets
from dataclasses import dataclass
from enum import StrEnum

from export_service.domain.accounts import Account, AccountSource, AccountStatus, NewAccount, Role
from export_service.domain.audit import AuditAction
from export_service.ports.accounts import AccountRepository
from export_service.ports.audit import AuditLog
from export_service.ports.clock import Clock
from export_service.ports.directory import Authenticator, DirectoryPerson, DirectoryUnavailable
from export_service.ports.security import PasswordHasher

MIN_PASSWORD_LENGTH = 12
# 15 random bytes: a 20-character one-time password from a reset, 120 bits of entropy.
ONE_TIME_PASSWORD_BYTES = 15
# A login form can send anything as a username; keep what the Audit Log stores short.
_MAX_AUDITED_USERNAME = 200


class LocalAdminPasswordMissing(RuntimeError):
    """The Local Admin doesn't exist yet and there is no initial password to create it with."""


class LocalAdminMissing(LookupError):
    """There's no Local Admin to reset yet: the service creates it on its first start."""


class PasswordRejected(ValueError):
    """A new password broke a rule; the message says which."""


class LoginOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    INVALID = "invalid"
    PENDING = "pending"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class LoginResult:
    outcome: LoginOutcome
    account: Account | None = None


class AuthService:
    def __init__(
        self,
        accounts: AccountRepository,
        audit: AuditLog,
        directory: Authenticator,
        hasher: PasswordHasher,
        clock: Clock,
        local_admin_username: str,
        local_admin_initial_password: str | None,
    ) -> None:
        self._accounts = accounts
        self._audit = audit
        self._directory = directory
        self._hasher = hasher
        self._clock = clock
        self._local_admin_username = local_admin_username
        self._local_admin_initial_password = local_admin_initial_password

    def ensure_local_admin(self) -> None:
        """Create the Local Admin on first start. Later starts never touch its password."""
        if self._accounts.get_by_username(self._local_admin_username) is not None:
            return
        if not self._local_admin_initial_password:
            raise LocalAdminPasswordMissing(
                "LOCAL_ADMIN_INITIAL_PASSWORD must be set the first time the service starts."
            )
        self._accounts.add(
            NewAccount(
                username=self._local_admin_username,
                source=AccountSource.LOCAL,
                status=AccountStatus.APPROVED,
                role=Role.ADMIN,
                display_name="Local Admin",
                password_hash=self._hasher.hash(self._local_admin_initial_password),
                must_change_password=True,
            ),
            created_at=self._clock.now(),
        )

    def reset_local_admin_password(self) -> str:
        """For a forgotten password: a new one-time password, returned once and never stored in the clear.

        Run from the server's console (`run.bat reset-admin-password`), so whoever runs it can already read
        .env and the database. The Local Admin must choose a new password at the next login.
        """
        admin = self._accounts.get_by_username(self._local_admin_username)
        if admin is None:
            raise LocalAdminMissing(f'There\'s no Local Admin called "{self._local_admin_username}" yet: start the '
                                    "service once, and it creates one from LOCAL_ADMIN_INITIAL_PASSWORD.")
        one_time = secrets.token_urlsafe(ONE_TIME_PASSWORD_BYTES)
        self._accounts.set_password(admin.id, self._hasher.hash(one_time), must_change_password=True)
        self._audit.record(self._clock.now(), None, AuditAction.LOCAL_ADMIN_PASSWORD_RESET, target_type="account",
                           target_id=admin.id, details={"via": "console"})
        return one_time

    def log_in(self, username: str, password: str, client_ip: str | None = None) -> LoginResult:
        """Check the credentials: locally for the Local Admin, against LDAP for everyone else.

        Every attempt is written to the Audit Log. The password never is.
        """
        username = username.strip()
        if username.lower() == self._local_admin_username.lower():
            return self._local_login(username, password, client_ip)
        return self._directory_login(username, password, client_ip)

    def _local_login(self, username: str, password: str, client_ip: str | None) -> LoginResult:
        account = self._accounts.get_by_username(username)
        if account is None or not account.password_hash:
            return self._refuse(LoginOutcome.INVALID, username, account, "no_local_password", client_ip)
        if not self._hasher.verify(account.password_hash, password):
            return self._refuse(LoginOutcome.INVALID, username, account, "wrong_password", client_ip)
        return self._succeed(account, client_ip)

    def _directory_login(self, username: str, password: str, client_ip: str | None) -> LoginResult:
        try:
            person = self._directory.authenticate(username, password)
        except DirectoryUnavailable:
            return self._refuse(LoginOutcome.UNAVAILABLE, username, None, "directory_unavailable", client_ip)
        if person is None:
            known = self._accounts.get_by_username(username) if username else None
            return self._refuse(LoginOutcome.INVALID, username, known, "wrong_credentials", client_ip)

        account = self._accounts.get_by_username(person.username)
        if account is None:
            account = self._request_access(person, client_ip)
            return self._refuse(LoginOutcome.PENDING, username, account, "access_pending", client_ip)
        if (account.display_name, account.email) != (person.display_name, person.email):
            self._accounts.update_profile(account.id, person.display_name, person.email)
        if account.status is AccountStatus.PENDING:
            return self._refuse(LoginOutcome.PENDING, username, account, "access_pending", client_ip)
        if not account.can_use_service:
            return self._refuse(LoginOutcome.DENIED, username, account, "access_denied", client_ip)
        return self._succeed(account, client_ip)

    def _request_access(self, person: DirectoryPerson, client_ip: str | None) -> Account:
        """The first successful LDAP login of someone unknown creates their Access Request."""
        now = self._clock.now()
        account = self._accounts.add(
            NewAccount(
                username=person.username,
                source=AccountSource.LDAP,
                status=AccountStatus.PENDING,
                role=None,
                display_name=person.display_name,
                email=person.email,
                requested_at=now,
            ),
            created_at=now,
        )
        self._audit.record(
            now,
            account.id,
            AuditAction.ACCESS_REQUESTED,
            target_type="account",
            target_id=account.id,
            details={"username": account.username, "client_ip": client_ip},
        )
        return account

    def _succeed(self, account: Account, client_ip: str | None) -> LoginResult:
        now = self._clock.now()
        self._accounts.record_login(account.id, now)
        self._audit.record(
            now,
            account.id,
            AuditAction.LOGIN_SUCCEEDED,
            target_type="account",
            target_id=account.id,
            details={"username": account.username, "client_ip": client_ip},
        )
        return LoginResult(LoginOutcome.SUCCEEDED, account)

    def _refuse(
        self,
        outcome: LoginOutcome,
        username: str,
        account: Account | None,
        reason: str,
        client_ip: str | None,
    ) -> LoginResult:
        self._audit.record(
            self._clock.now(),
            None,
            AuditAction.LOGIN_FAILED,
            target_type="account" if account else None,
            target_id=account.id if account else None,
            details={"username": username[:_MAX_AUDITED_USERNAME], "reason": reason, "client_ip": client_ip},
        )
        return LoginResult(outcome, account)

    def change_password(self, account_id: int, new_password: str, confirm_password: str) -> None:
        """Set a new password. Raises PasswordRejected with a message the person can act on."""
        account = self._accounts.get(account_id)
        if account is None or not account.password_hash:
            raise PasswordRejected("This account doesn't have a local password.")
        if len(new_password) < MIN_PASSWORD_LENGTH:
            raise PasswordRejected(f"The new password must be at least {MIN_PASSWORD_LENGTH} characters.")
        if new_password != confirm_password:
            raise PasswordRejected("The two passwords do not match.")
        if self._hasher.verify(account.password_hash, new_password):
            raise PasswordRejected("The new password must be different from your current password.")
        self._accounts.set_password(account_id, self._hasher.hash(new_password), must_change_password=False)

    def account_for_session(self, account_id: int) -> Account | None:
        """The Account behind a session, read fresh so a revoke or demotion takes effect at once."""
        account = self._accounts.get(account_id)
        if account is None or not account.can_use_service:
            return None
        return account
