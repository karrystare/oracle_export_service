"""Accounts and Roles (see GLOSSARY.md: Account, Local Admin, Role, Access Request)."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    USER = "user"


class AccountStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    DISABLED = "disabled"


class AccountSource(StrEnum):
    LOCAL = "local"
    LDAP = "ldap"


@dataclass(frozen=True)
class Account:
    id: int
    username: str
    source: AccountSource
    status: AccountStatus
    role: Role | None
    display_name: str | None = None
    email: str | None = None
    password_hash: str | None = None
    must_change_password: bool = False
    last_login_at: datetime | None = None
    requested_at: datetime | None = None
    decided_by: int | None = None
    decided_at: datetime | None = None

    @property
    def name(self) -> str:
        return self.display_name or self.username

    @property
    def is_local_admin(self) -> bool:
        return self.source is AccountSource.LOCAL

    @property
    def can_use_service(self) -> bool:
        return self.status is AccountStatus.APPROVED and self.role is not None

    @property
    def is_admin(self) -> bool:
        return self.can_use_service and self.role is Role.ADMIN


@dataclass(frozen=True)
class NewAccount:
    username: str
    source: AccountSource
    status: AccountStatus
    role: Role | None
    display_name: str | None = None
    email: str | None = None
    password_hash: str | None = None
    must_change_password: bool = False
    requested_at: datetime | None = None
