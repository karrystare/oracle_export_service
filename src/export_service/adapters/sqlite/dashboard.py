"""The dashboard's figures, read straight from SQLite, so the team's own dashboard can read the same rows."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from export_service.adapters.sqlite.database import Database
from export_service.domain.dashboard import MEASURED, Ceiling, DayCounts, PeakBar, RunningJob
from export_service.domain.jobs import JobKind, JobStage, JobStatus
from export_service.domain.ramp import RampStatus

_COUNTED = (JobKind.EXPORT.value, JobKind.SCHEDULED.value)
_MEASURED = tuple(status.value for status in MEASURED)


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class SqliteDashboardQueries:
    def __init__(self, database: Database) -> None:
        self._db = database

    def _rows(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with closing(self._db.connect()) as conn:
            conn.row_factory = sqlite3.Row
            return conn.execute(sql, params).fetchall()

    def running(self) -> list[RunningJob]:
        rows = self._rows(
            """
            SELECT j.id, j.kind, json_extract(j.definition_snapshot, '$.name') AS definition_name, j.requested_by,
                   COALESCE(a.display_name, a.username) AS requested_by_name, j.stage, j.started_at,
                   j.ramp_step_no, r.steps AS ramp_steps,
                   (SELECT rss_bytes FROM job_events WHERE job_id = j.id AND rss_bytes IS NOT NULL
                    ORDER BY ts DESC, id DESC LIMIT 1) AS memory_now,
                   (SELECT rows_done FROM job_events WHERE job_id = j.id AND rows_done IS NOT NULL
                    ORDER BY ts DESC, id DESC LIMIT 1) AS rows_done
            FROM jobs j
            LEFT JOIN accounts a ON a.id = j.requested_by
            LEFT JOIN ramp_tests r ON r.id = j.ramp_test_id
            WHERE j.status = ?
            ORDER BY j.id
            """,
            (JobStatus.RUNNING.value,),
        )
        return [
            RunningJob(
                job_id=row["id"], kind=JobKind(row["kind"]), definition_name=row["definition_name"],
                requested_by=row["requested_by"], requested_by_name=row["requested_by_name"],
                stage=JobStage(row["stage"]), started_at=_time(row["started_at"]), rows_done=row["rows_done"],
                memory_now=row["memory_now"], ramp_step_no=row["ramp_step_no"],
                ramp_planned_steps=len(json.loads(row["ramp_steps"])) if row["ramp_steps"] else None,
            )
            for row in rows
        ]

    def queued_count(self) -> int:
        return self._rows("SELECT COUNT(*) AS n FROM jobs WHERE status = ?", (JobStatus.QUEUED.value,))[0]["n"]

    def day_counts(self, start: datetime, end: datetime) -> DayCounts:
        rows = self._rows(
            "SELECT status, COUNT(*) AS n FROM jobs WHERE kind IN (?, ?) AND status != ? "
            "AND queued_at >= ? AND queued_at < ? GROUP BY status",
            (*_COUNTED, JobStatus.SKIPPED.value, _utc(start), _utc(end)),
        )
        statuses = {JobStatus(row["status"]): row["n"] for row in rows}
        return DayCounts(jobs=sum(statuses.values()),
                         failures={status: n for status, n in statuses.items() if status.is_failure})

    def peaks(self, since: datetime) -> list[PeakBar]:
        rows = self._rows(
            "SELECT id, kind, requested_by, json_extract(definition_snapshot, '$.name') AS definition_name, "
            "finished_at, peak_rss_bytes, status FROM jobs "
            "WHERE finished_at >= ? AND peak_rss_bytes IS NOT NULL AND status NOT IN (?, ?) "
            "ORDER BY finished_at, id",
            (_utc(since), JobStatus.QUEUED.value, JobStatus.RUNNING.value),
        )
        return [PeakBar(job_id=row["id"], kind=JobKind(row["kind"]), requested_by=row["requested_by"],
                        definition_name=row["definition_name"], finished_at=_time(row["finished_at"]),
                        peak_bytes=row["peak_rss_bytes"], status=JobStatus(row["status"])) for row in rows]

    def ceilings(self) -> list[Ceiling]:
        marks = ", ".join("?" * len(_MEASURED))
        rows = self._rows(
            f"""
            SELECT r.id, d.name, r.status, r.last_pass_rows, r.first_fail_rows, r.is_demo
            FROM ramp_tests r JOIN definitions d ON d.id = r.definition_id
            WHERE d.deleted_at IS NULL
              AND r.id = (SELECT newest.id FROM ramp_tests newest
                          WHERE newest.definition_id = r.definition_id AND newest.status IN ({marks})
                          ORDER BY newest.finished_at DESC, newest.id DESC LIMIT 1)
            ORDER BY d.name COLLATE NOCASE
            """,
            _MEASURED,
        )
        return [Ceiling(ramp_test_id=row["id"], definition_name=row["name"], status=RampStatus(row["status"]),
                        last_pass_rows=row["last_pass_rows"], first_fail_rows=row["first_fail_rows"],
                        is_demo=bool(row["is_demo"])) for row in rows]
