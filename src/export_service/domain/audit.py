"""The Audit Log: who did what, and when (see GLOSSARY.md: Audit Log)."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class AuditAction(StrEnum):
    LOGIN_SUCCEEDED = "login_succeeded"
    LOGIN_FAILED = "login_failed"
    LOCAL_ADMIN_PASSWORD_RESET = "local_admin_password_reset"
    ACCESS_REQUESTED = "access_requested"
    ACCESS_APPROVED = "access_approved"
    ACCESS_REJECTED = "access_rejected"
    ROLE_CHANGED = "role_changed"
    ACCOUNT_DISABLED = "account_disabled"
    ACCOUNT_RE_ENABLED = "account_re_enabled"
    DEFINITION_CREATED = "definition_created"
    DEFINITION_UPDATED = "definition_updated"
    DEFINITION_DELETED = "definition_deleted"
    JOB_CANCELLED = "job_cancelled"
    RAMP_TEST_STARTED = "ramp_test_started"
    RAMP_TEST_NARROWED = "ramp_test_narrowed"
    SCHEDULE_CHANGED = "schedule_changed"
    SCHEDULE_RUN_NOW = "schedule_run_now"


@dataclass(frozen=True)
class AuditEntry:
    id: int
    at: datetime
    actor_account_id: int | None
    action: AuditAction
    target_type: str | None = None
    target_id: int | None = None
    details: dict = field(default_factory=dict)
