from datetime import datetime
from typing import Protocol

from export_service.domain.audit import AuditAction, AuditEntry


class AuditLog(Protocol):
    def record(
        self,
        at: datetime,
        actor_account_id: int | None,
        action: AuditAction,
        target_type: str | None = None,
        target_id: int | None = None,
        details: dict | None = None,
    ) -> None: ...

    def recent(self, limit: int = 50) -> list[AuditEntry]:
        """The newest entries first."""
        ...
