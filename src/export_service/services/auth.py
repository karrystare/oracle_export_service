"""Logging in, the Local Admin, and which Account a session belongs to."""

from export_service.domain.accounts import Account, AccountSource, AccountStatus, NewAccount, Role
from export_service.domain.audit import AuditAction
from export_service.ports.accounts import AccountRepository
from export_service.ports.audit import AuditLog
from export_service.ports.clock import Clock
from export_service.ports.security import PasswordHasher


MIN_PASSWORD_LENGTH = 12
# A login form can send anything as a username; keep what the Audit Log stores short.
_MAX_AUDITED_USERNAME = 200


class LocalAdminPasswordMissing(RuntimeError):
    """The Local Admin doesn't exist yet and there is no initial password to create it with."""


class PasswordRejected(ValueError):
    """A new password broke a rule; the message says which."""


class AuthService:
    def __init__(
        self,
        accounts: AccountRepository,
        audit: AuditLog,
        hasher: PasswordHasher,
        clock: Clock,
        local_admin_username: str,
        local_admin_initial_password: str | None,
    ) -> None:
        self._accounts = accounts
        self._audit = audit
        self._hasher = hasher
        self._clock = clock
        self._local_admin_username = local_admin_username
        self._local_admin_initial_password = local_admin_initial_password
        # Checked against when the username is unknown, so a wrong username takes as long as a wrong password.
        self._dummy_hash = hasher.hash("not-a-real-password")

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

    def log_in(self, username: str, password: str, client_ip: str | None = None) -> Account | None:
        """The Account for these credentials, or None. Only the Local Admin logs in locally.

        Every attempt, successful or not, is written to the Audit Log. The password never is.
        """
        account = self._accounts.get_by_username(username)
        if account is None:
            self._hasher.verify(self._dummy_hash, password)
            return self._refuse(username, None, "unknown_account", client_ip)
        if not account.is_local_admin or not account.password_hash:
            self._hasher.verify(self._dummy_hash, password)
            return self._refuse(username, account, "no_local_password", client_ip)
        if not self._hasher.verify(account.password_hash, password):
            return self._refuse(username, account, "wrong_password", client_ip)
        if not account.can_use_service:
            return self._refuse(username, account, "account_not_approved", client_ip)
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
        return account

    def _refuse(self, username: str, account: Account | None, reason: str, client_ip: str | None) -> None:
        self._audit.record(
            self._clock.now(),
            None,
            AuditAction.LOGIN_FAILED,
            target_type="account" if account else None,
            target_id=account.id if account else None,
            details={"username": username[:_MAX_AUDITED_USERNAME], "reason": reason, "client_ip": client_ip},
        )
        return None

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
