"""The Audit Log: who did what, and when (see GLOSSARY.md: Audit Log)."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class AuditAction(StrEnum):
    LOGIN_SUCCEEDED = "login_succeeded"
    LOGIN_FAILED = "login_failed"


@dataclass(frozen=True)
class AuditEntry:
    id: int
    at: datetime
    actor_account_id: int | None
    action: AuditAction
    target_type: str | None = None
    target_id: int | None = None
    details: dict = field(default_factory=dict)
