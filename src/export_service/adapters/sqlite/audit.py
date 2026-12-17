"""The Audit Log stored in SQLite. Entries are only ever added, never changed."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime

from export_service.adapters.sqlite.database import Database
from export_service.domain.audit import AuditAction, AuditEntry


class SqliteAuditLog:
    def __init__(self, database: Database) -> None:
        self._db = database

    def record(
        self,
        at: datetime,
        actor_account_id: int | None,
        action: AuditAction,
        target_type: str | None = None,
        target_id: int | None = None,
        details: dict | None = None,
    ) -> None:
        with closing(self._db.connect()) as conn:
            conn.execute(
                "INSERT INTO audit_log (ts, actor_account_id, action, target_type, target_id, details) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (at.isoformat(), actor_account_id, action.value, target_type, target_id, json.dumps(details or {})),
            )

    def recent(self, limit: int = 50) -> list[AuditEntry]:
        with closing(self._db.connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT id, ts, actor_account_id, action, target_type, target_id, details "
                "FROM audit_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            AuditEntry(
                id=row["id"],
                at=datetime.fromisoformat(row["ts"]),
                actor_account_id=row["actor_account_id"],
                action=AuditAction(row["action"]),
                target_type=row["target_type"],
                target_id=row["target_id"],
                details=json.loads(row["details"]),
            )
            for row in rows
        ]
