"""Deciding who may use the service: Access Requests, Roles, disabling (spec §6.3).

The rules live here, not in the UI, so they hold however the service is called:
only Admins decide, nobody changes their own access, and the Local Admin can't be changed.
"""

from collections.abc import Callable

from export_service.domain.accounts import Account, AccountStatus, Role
from export_service.domain.audit import AuditAction
from export_service.ports.accounts import AccountRepository
from export_service.ports.audit import AuditLog
from export_service.ports.clock import Clock
from export_service.ports.jobs import QueuedExportCanceller


class AccessChangeRefused(ValueError):
    """The change isn't allowed; the message says why, in words an Admin can act on."""


class AccessAdminService:
    def __init__(
        self,
        accounts: AccountRepository,
        audit: AuditLog,
        clock: Clock,
        queued_exports: QueuedExportCanceller | None = None,
    ) -> None:
        self._accounts = accounts
        self._audit = audit
        self._clock = clock
        self._queued_exports = queued_exports

    def accounts_with_status(self, status: AccountStatus) -> list[Account]:
        return self._accounts.with_status(status)

    def pending_count(self) -> int:
        return self._accounts.count_with_status(AccountStatus.PENDING)

    def approve(self, actor: Account, account_id: int, role: Role) -> None:
        self._change(
            actor,
            account_id,
            allowed_from={AccountStatus.PENDING, AccountStatus.REJECTED},
            action=AuditAction.ACCESS_APPROVED,
            new_access=lambda account: (AccountStatus.APPROVED, role),
        )

    def reject(self, actor: Account, account_id: int) -> None:
        self._change(
            actor,
            account_id,
            allowed_from={AccountStatus.PENDING},
            action=AuditAction.ACCESS_REJECTED,
            new_access=lambda account: (AccountStatus.REJECTED, None),
        )

    def change_role(self, actor: Account, account_id: int, role: Role) -> None:
        self._change(
            actor,
            account_id,
            allowed_from={AccountStatus.APPROVED},
            action=AuditAction.ROLE_CHANGED,
            new_access=lambda account: (AccountStatus.APPROVED, role),
        )

    def disable(self, actor: Account, account_id: int) -> None:
        self._change(
            actor,
            account_id,
            allowed_from={AccountStatus.APPROVED},
            action=AuditAction.ACCOUNT_DISABLED,
            # The Role is kept, so re-enabling gives the same access back.
            new_access=lambda account: (AccountStatus.DISABLED, account.role),
        )
        # Its queued Exports won't run; one already running is left to finish.
        if self._queued_exports is not None:
            self._queued_exports.cancel_queued_exports(account_id, by=actor, reason="the account was disabled")

    def re_enable(self, actor: Account, account_id: int) -> None:
        self._change(
            actor,
            account_id,
            allowed_from={AccountStatus.DISABLED},
            action=AuditAction.ACCOUNT_RE_ENABLED,
            new_access=lambda account: (AccountStatus.APPROVED, account.role or Role.USER),
        )

    def _change(
        self,
        actor: Account,
        account_id: int,
        allowed_from: set[AccountStatus],
        action: AuditAction,
        new_access: Callable[[Account], tuple[AccountStatus, Role | None]],
    ) -> None:
        if not actor.is_admin:
            raise AccessChangeRefused("Only Admins can change who has access.")
        account = self._accounts.get(account_id)
        if account is None:
            raise AccessChangeRefused("That account doesn't exist.")
        if account.is_local_admin:
            raise AccessChangeRefused("The Local Admin can't be changed.")
        if account.id == actor.id:
            raise AccessChangeRefused("You can't change your own access. Ask another Admin.")
        if account.status not in allowed_from:
            raise AccessChangeRefused(f"{account.name} is {account.status.value}, so that change doesn't apply.")

        status, role = new_access(account)
        now = self._clock.now()
        self._accounts.set_access(account.id, status, role, decided_by=actor.id, decided_at=now)
        self._audit.record(
            now,
            actor.id,
            action,
            target_type="account",
            target_id=account.id,
            details={
                "username": account.username,
                "from_status": account.status.value,
                "to_status": status.value,
                "from_role": account.role.value if account.role else None,
                "to_role": role.value if role else None,
            },
        )
