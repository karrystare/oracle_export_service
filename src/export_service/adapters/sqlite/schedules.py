"""Schedules and Latest Output references in SQLite."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from export_service.adapters.sqlite.database import Database
from export_service.adapters.sqlite.jobs import SqliteJobRepository, insert_job
from export_service.domain.jobs import Job, JobStatus, LatestOutput, OutputKind
from export_service.domain.schedules import Schedule
from export_service.ports.jobs import NewJob

_SELECT = """
    SELECT s.*, COALESCE(a.display_name, a.username) AS updated_by_name, d.name AS definition_name,
           j.status AS last_job_status
    FROM schedules s
    LEFT JOIN accounts a ON a.id = s.updated_by
    LEFT JOIN definitions d ON d.id = s.definition_id
    LEFT JOIN jobs j ON j.id = s.last_job_id
"""


def _utc(moment: datetime) -> str:
    # One format for every stored time, so they compare as text.
    return moment.astimezone(UTC).isoformat()


class SqliteScheduleRepository:
    def __init__(self, database: Database) -> None:
        self._db = database
        self._jobs = SqliteJobRepository(database)

    def get(self, definition_id: int) -> Schedule | None:
        found = self._query(f"{_SELECT} WHERE s.definition_id = ?", (definition_id,))
        return found[0] if found else None

    def list(self) -> list[Schedule]:
        return self._query(f"{_SELECT} ORDER BY s.definition_id", ())

    def due(self, now: datetime) -> list[Schedule]:
        return self._query(f"{_SELECT} WHERE s.enabled = 1 AND s.next_run_at <= ? ORDER BY s.next_run_at",
                           (_utc(now),))

    def save(self, definition_id: int, cron_expr: str, enabled: bool, param_values: dict[str, str],
             next_run_at: datetime | None, by: int, at: datetime) -> Schedule:
        with closing(self._db.connect()) as conn:
            conn.execute(
                "INSERT INTO schedules (definition_id, cron_expr, enabled, param_values, next_run_at, updated_by, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (definition_id) DO UPDATE SET cron_expr = excluded.cron_expr, "
                "enabled = excluded.enabled, param_values = excluded.param_values, "
                "next_run_at = excluded.next_run_at, updated_by = excluded.updated_by, "
                "updated_at = excluded.updated_at",
                (definition_id, cron_expr, int(enabled), json.dumps(param_values),
                 _utc(next_run_at) if next_run_at else None, by, _utc(at)),
            )
        return self.get(definition_id)

    def claim(self, schedule_id: int, due_at: datetime, next_run_at: datetime, job: NewJob) -> Job | None:
        with closing(self._db.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")  # the Job and the Schedule's new time, together or not at all
            try:
                moved = conn.execute(
                    "UPDATE schedules SET next_run_at = ? WHERE id = ? AND enabled = 1 AND next_run_at = ?",
                    (_utc(next_run_at), schedule_id, _utc(due_at)),
                ).rowcount
                if not moved:
                    conn.execute("ROLLBACK")
                    return None
                job_id = insert_job(conn, job)
                if job.status is JobStatus.QUEUED:  # last_job_id is the last run that started; a skip isn't one
                    conn.execute("UPDATE schedules SET last_job_id = ? WHERE id = ?", (job_id, schedule_id))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return self._jobs.get(job_id)

    def switch_off(self, definition_id: int) -> None:
        with closing(self._db.connect()) as conn, conn:
            conn.execute("UPDATE schedules SET enabled = 0, next_run_at = NULL WHERE definition_id = ?",
                         (definition_id,))

    def record_run(self, schedule_id: int, job: NewJob) -> Job:
        with closing(self._db.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                job_id = insert_job(conn, job)
                conn.execute("UPDATE schedules SET last_job_id = ? WHERE id = ?", (job_id, schedule_id))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return self._jobs.get(job_id)

    def _query(self, sql: str, params: tuple) -> list[Schedule]:
        with closing(self._db.connect()) as conn:
            conn.row_factory = sqlite3.Row
            return [_schedule(row) for row in conn.execute(sql, params).fetchall()]


def _schedule(row: sqlite3.Row) -> Schedule:
    return Schedule(
        id=row["id"],
        definition_id=row["definition_id"],
        cron_expr=row["cron_expr"],
        enabled=bool(row["enabled"]),
        param_values=json.loads(row["param_values"]),
        next_run_at=datetime.fromisoformat(row["next_run_at"]) if row["next_run_at"] else None,
        last_job_id=row["last_job_id"],
        updated_by=row["updated_by"],
        updated_at=datetime.fromisoformat(row["updated_at"]),
        updated_by_name=row["updated_by_name"],
        definition_name=row["definition_name"],
        last_job_status=JobStatus(row["last_job_status"]) if row["last_job_status"] else None,
    )


class SqliteLatestOutputRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def for_definition(self, definition_id: int) -> list[LatestOutput]:
        return self._query("SELECT * FROM latest_outputs WHERE definition_id = ? ORDER BY output_type",
                           (definition_id,))

    def list(self) -> list[LatestOutput]:
        return self._query("SELECT * FROM latest_outputs ORDER BY definition_id, output_type", ())

    def replace(self, definition_id: int, outputs: list[LatestOutput]) -> list[LatestOutput]:
        with closing(self._db.connect()) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            try:
                old = [_latest(row) for row in conn.execute(
                    "SELECT * FROM latest_outputs WHERE definition_id = ?", (definition_id,)).fetchall()]
                conn.execute("DELETE FROM latest_outputs WHERE definition_id = ?", (definition_id,))
                conn.executemany(
                    "INSERT INTO latest_outputs (definition_id, output_type, file_path, size_bytes, sha256, job_id, "
                    "produced_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [(o.definition_id, o.kind.value, o.file_path, o.size_bytes, o.sha256, o.job_id,
                      _utc(o.produced_at)) for o in outputs],
                )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return old

    def _query(self, sql: str, params: tuple) -> list[LatestOutput]:
        with closing(self._db.connect()) as conn:
            conn.row_factory = sqlite3.Row
            return [_latest(row) for row in conn.execute(sql, params).fetchall()]


def _latest(row: sqlite3.Row) -> LatestOutput:
    return LatestOutput(
        definition_id=row["definition_id"],
        kind=OutputKind(row["output_type"]),
        file_path=row["file_path"],
        size_bytes=row["size_bytes"],
        sha256=row["sha256"],
        job_id=row["job_id"],
        produced_at=datetime.fromisoformat(row["produced_at"]),
    )
