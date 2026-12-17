"""Ramp Tests in SQLite. Their steps are ordinary Jobs, found by ramp_test_id."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from enum import Enum

from export_service.adapters.sqlite.database import Database
from export_service.domain.jobs import DefinitionSnapshot
from export_service.domain.ramp import RampStatus, RampTest
from export_service.ports.ramp import NewRampTest

_SELECT = """
    SELECT r.*, COALESCE(a.display_name, a.username) AS created_by_name,
           d.deleted_at IS NOT NULL AS definition_deleted
    FROM ramp_tests r
    JOIN definitions d ON d.id = r.definition_id
    LEFT JOIN accounts a ON a.id = r.created_by
"""

# Columns update() may set. Anything else is a programming error, never SQL from outside.
_UPDATABLE = {"status", "finished_at", "last_pass_rows", "first_fail_rows", "outcome_text", "steps", "narrow_down"}


class SqliteRampTestRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def add(self, ramp: NewRampTest) -> RampTest:
        with closing(self._db.connect()) as conn:
            conn.execute("BEGIN")  # the test and its Template are stored together, or not at all
            try:
                cursor = conn.execute(
                    "INSERT INTO ramp_tests (definition_id, definition_snapshot, params, steps, memory_cap_bytes, "
                    "narrow_down, fetch_method, status, created_by, started_at, is_demo) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (ramp.definition_id, json.dumps(ramp.snapshot.to_dict()), json.dumps(ramp.params),
                     json.dumps(ramp.steps), ramp.memory_cap_bytes, int(ramp.narrow_down), ramp.fetch_method,
                     RampStatus.WAITING_FOR_IDLE.value, ramp.created_by, ramp.started_at.isoformat(),
                     int(ramp.is_demo)),
                )
                ramp_test_id = cursor.lastrowid
                if ramp.template is not None:
                    conn.execute("INSERT INTO ramp_test_templates (ramp_test_id, data) VALUES (?, ?)",
                                 (ramp_test_id, ramp.template))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return self.get(ramp_test_id)

    def template(self, ramp_test_id: int) -> bytes | None:
        with closing(self._db.connect()) as conn:
            row = conn.execute("SELECT data FROM ramp_test_templates WHERE ramp_test_id = ?",
                               (ramp_test_id,)).fetchone()
        return bytes(row[0]) if row else None

    def get(self, ramp_test_id: int) -> RampTest | None:
        found = self._query(f"{_SELECT} WHERE r.id = ?", (ramp_test_id,))
        return found[0] if found else None

    def list(self, limit: int = 200) -> list[RampTest]:
        return self._query(f"{_SELECT} ORDER BY r.id DESC LIMIT ?", (limit,))

    def unfinished(self) -> list[RampTest]:
        return self._query(f"{_SELECT} WHERE r.status IN (?, ?) ORDER BY r.id",
                           (RampStatus.WAITING_FOR_IDLE.value, RampStatus.RUNNING.value))

    def update(self, ramp_test_id: int, **fields) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"Not ramp_tests columns: {sorted(unknown)}")
        assignments = ", ".join(f"{column} = ?" for column in fields)
        with closing(self._db.connect()) as conn:
            conn.execute(f"UPDATE ramp_tests SET {assignments} WHERE id = ?",
                         (*map(_stored, fields.values()), ramp_test_id))

    def _query(self, sql: str, params: tuple) -> list[RampTest]:
        with closing(self._db.connect()) as conn:
            conn.row_factory = sqlite3.Row
            return [_ramp(row) for row in conn.execute(sql, params).fetchall()]


def _stored(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return json.dumps(value)
    return value


def _ramp(row: sqlite3.Row) -> RampTest:
    return RampTest(
        id=row["id"],
        definition_id=row["definition_id"],
        snapshot=DefinitionSnapshot.from_dict(json.loads(row["definition_snapshot"])),
        params=json.loads(row["params"]),
        steps=json.loads(row["steps"]),
        memory_cap_bytes=row["memory_cap_bytes"],
        narrow_down=bool(row["narrow_down"]),
        fetch_method=row["fetch_method"],
        status=RampStatus(row["status"]),
        created_by=row["created_by"],
        started_at=datetime.fromisoformat(row["started_at"]),
        is_demo=bool(row["is_demo"]),
        finished_at=datetime.fromisoformat(row["finished_at"]) if row["finished_at"] else None,
        last_pass_rows=row["last_pass_rows"],
        first_fail_rows=row["first_fail_rows"],
        outcome_text=row["outcome_text"],
        created_by_name=row["created_by_name"],
        definition_deleted=bool(row["definition_deleted"]),
    )
