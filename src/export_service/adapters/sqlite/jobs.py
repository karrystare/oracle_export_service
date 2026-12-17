"""The Job Log in SQLite. Only the main process writes to it; Workers report over a pipe."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from enum import Enum

from export_service.adapters.sqlite.database import Database
from export_service.domain.jobs import DefinitionSnapshot, Job, JobEvent, JobKind, JobStage, JobStatus
from export_service.ports.jobs import NewJob

_SELECT = """
    SELECT j.*, COALESCE(a.display_name, a.username) AS requested_by_name,
           d.deleted_at IS NOT NULL AS definition_deleted
    FROM jobs j
    JOIN definitions d ON d.id = j.definition_id
    LEFT JOIN accounts a ON a.id = j.requested_by
"""

# Columns update() may set. Anything else is a programming error, never SQL from outside.
_UPDATABLE = {
    "status", "stage", "error_type", "error_message", "started_at", "finished_at", "rows", "columns", "sheets",
    "fetch_ms", "xlsx_ms", "json_ms", "peak_rss_bytes", "memory_cap_bytes", "rows_done_at_failure", "xlsx_bytes",
    "json_bytes", "host_total_mem", "host_avail_mem_at_start", "concurrent_jobs_at_start", "worker_pid",
    "fetch_method", "cleaning_counts",
}


def insert_job(conn: sqlite3.Connection, job: NewJob) -> int:
    """Insert a Job on this connection, so a caller can make it part of a bigger transaction."""
    cursor = conn.execute(
        "INSERT INTO jobs (kind, definition_id, definition_snapshot, params, requested_by, row_limit, "
        "memory_cap_bytes, ramp_test_id, ramp_step_no, retry_of_job_id, schedule_id, is_catch_up, "
        "schedule_edited_by, status, stage, queued_at, finished_at, error_message) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (job.kind.value, job.definition_id, job.snapshot_json, job.params_json, job.requested_by,
         job.row_limit, job.memory_cap_bytes, job.ramp_test_id, job.ramp_step_no, job.retry_of_job_id,
         job.schedule_id, int(job.is_catch_up), job.schedule_edited_by,
         job.status.value, JobStage.QUEUED.value, job.queued_at.isoformat(),
         job.finished_at.isoformat() if job.finished_at else None, job.error_message),
    )
    return cursor.lastrowid


class SqliteJobRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def add(self, job: NewJob) -> Job:
        with closing(self._db.connect()) as conn:
            job_id = insert_job(conn, job)
        return self.get(job_id)

    def get(self, job_id: int) -> Job | None:
        rows = self._query(f"{_SELECT} WHERE j.id = ?", (job_id,))
        return rows[0] if rows else None

    def find(self, requested_by=None, definition_id=None, status=None, limit: int = 200) -> list[Job]:
        clauses, params = [], []
        for column, value in (("j.requested_by", requested_by), ("j.definition_id", definition_id),
                              ("j.status", status.value if status else None)):
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return self._query(f"{_SELECT} {where} ORDER BY j.id DESC LIMIT ?", (*params, limit))

    def ramp_steps(self, ramp_test_id: int) -> list[Job]:
        return self._query(f"{_SELECT} WHERE j.ramp_test_id = ? ORDER BY j.id", (ramp_test_id,))

    def last_runs(self) -> dict[int, Job]:
        rows = self._query(
            # A skipped occurrence isn't a run: the run it waited for stays the one shown.
            f"{_SELECT} WHERE j.id IN (SELECT MAX(id) FROM jobs WHERE kind IN (?, ?) AND status != ? "
            "GROUP BY definition_id)",
            (JobKind.EXPORT.value, JobKind.SCHEDULED.value, JobStatus.SKIPPED.value),
        )
        return {job.definition_id: job for job in rows}

    def update(self, job_id: int, **fields) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"Not Job Log columns: {sorted(unknown)}")
        assignments = ", ".join(f'"{column}" = ?' for column in fields)
        with closing(self._db.connect()) as conn:
            conn.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", (*map(_stored, fields.values()), job_id))

    def unfinished(self) -> list[Job]:
        return self._query(f"{_SELECT} WHERE j.status IN (?, ?) ORDER BY j.id",
                           (JobStatus.QUEUED.value, JobStatus.RUNNING.value))

    def delete_events_before(self, cutoff: datetime) -> int:
        with closing(self._db.connect()) as conn:
            return conn.execute("DELETE FROM job_events WHERE ts < ?", (cutoff.astimezone(UTC).isoformat(),)).rowcount

    def add_event(self, event: JobEvent) -> None:
        with closing(self._db.connect()) as conn:
            conn.execute(
                "INSERT INTO job_events (job_id, ts, stage, message, rss_bytes, rows_done) VALUES (?, ?, ?, ?, ?, ?)",
                (event.job_id, event.ts.isoformat(), event.stage.value if event.stage else None, event.message,
                 event.rss_bytes, event.rows_done),
            )

    def events(self, job_id: int) -> list[JobEvent]:
        with closing(self._db.connect()) as conn:
            rows = conn.execute(
                "SELECT job_id, ts, stage, message, rss_bytes, rows_done FROM job_events WHERE job_id = ? "
                "ORDER BY ts, id", (job_id,)).fetchall()
        return [JobEvent(job_id=row[0], ts=_time(row[1]), stage=JobStage(row[2]) if row[2] else None,
                         message=row[3], rss_bytes=row[4], rows_done=row[5]) for row in rows]

    def _query(self, sql: str, params: tuple) -> list[Job]:
        with closing(self._db.connect()) as conn:
            conn.row_factory = sqlite3.Row
            return [_job(row) for row in conn.execute(sql, params)]


def _stored(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return json.dumps(value)
    return value


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _job(row: sqlite3.Row) -> Job:
    return Job(
        id=row["id"],
        kind=JobKind(row["kind"]),
        definition_id=row["definition_id"],
        snapshot=DefinitionSnapshot.from_dict(json.loads(row["definition_snapshot"])),
        params=json.loads(row["params"]),
        requested_by=row["requested_by"],
        status=JobStatus(row["status"]),
        stage=JobStage(row["stage"]),
        queued_at=_time(row["queued_at"]),
        started_at=_time(row["started_at"]),
        finished_at=_time(row["finished_at"]),
        error_type=row["error_type"],
        error_message=row["error_message"],
        rows=row["rows"],
        columns=row["columns"],
        sheets=row["sheets"],
        fetch_ms=row["fetch_ms"],
        xlsx_ms=row["xlsx_ms"],
        json_ms=row["json_ms"],
        xlsx_bytes=row["xlsx_bytes"],
        json_bytes=row["json_bytes"],
        worker_pid=row["worker_pid"],
        fetch_method=row["fetch_method"],
        peak_rss_bytes=row["peak_rss_bytes"],
        memory_cap_bytes=row["memory_cap_bytes"],
        rows_done_at_failure=row["rows_done_at_failure"],
        host_total_mem=row["host_total_mem"],
        host_avail_mem_at_start=row["host_avail_mem_at_start"],
        concurrent_jobs_at_start=row["concurrent_jobs_at_start"],
        row_limit=row["row_limit"],
        ramp_test_id=row["ramp_test_id"],
        ramp_step_no=row["ramp_step_no"],
        retry_of_job_id=row["retry_of_job_id"],
        schedule_id=row["schedule_id"],
        is_catch_up=bool(row["is_catch_up"]),
        schedule_edited_by=row["schedule_edited_by"],
        requested_by_name=row["requested_by_name"],
        definition_deleted=bool(row["definition_deleted"]),
        cleaning_counts=json.loads(row["cleaning_counts"]) if row["cleaning_counts"] else {},
    )
