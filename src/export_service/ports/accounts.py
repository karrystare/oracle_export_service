from datetime import datetime
from typing import Protocol

from export_service.domain.accounts import Account, AccountStatus, NewAccount, Role


class AccountRepository(Protocol):
    def get(self, account_id: int) -> Account | None: ...

    def get_by_username(self, username: str) -> Account | None:
        """Usernames match case-insensitively."""
        ...

    def add(self, account: NewAccount, created_at: datetime) -> Account: ...

    def set_password(self, account_id: int, password_hash: str, must_change_password: bool) -> None: ...

    def record_login(self, account_id: int, at: datetime) -> None: ...

    def set_access(self, account_id: int, status: AccountStatus, role: Role | None) -> None: ...
