"""Request metrics in the http_metrics table: one row per minute, route, method and status class."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from export_service.adapters.sqlite.database import Database
from export_service.domain.http_metrics import HttpMetric


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


class SqliteHttpMetricsStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    def add(self, metrics: list[HttpMetric]) -> None:
        if not metrics:
            return
        with closing(self._db.connect()) as conn:
            conn.execute("BEGIN")
            try:
                conn.executemany(
                    "INSERT INTO http_metrics (minute, route, method, status_class, count, total_ms, max_ms) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (minute, route, method, status_class) DO UPDATE SET "
                    "count = count + excluded.count, total_ms = total_ms + excluded.total_ms, "
                    "max_ms = MAX(max_ms, excluded.max_ms)",
                    [(_utc(m.minute), m.route, m.method, m.status_class, m.count, m.total_ms, m.max_ms)
                     for m in metrics],
                )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def since(self, cutoff: datetime) -> list[HttpMetric]:
        with closing(self._db.connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT * FROM http_metrics WHERE minute >= ? ORDER BY minute, route, method, "
                                "status_class", (_utc(cutoff),)).fetchall()
        return [HttpMetric(datetime.fromisoformat(row["minute"]), row["route"], row["method"], row["status_class"],
                           row["count"], row["total_ms"], row["max_ms"]) for row in rows]

    def delete_before(self, cutoff: datetime) -> int:
        with closing(self._db.connect()) as conn:
            return conn.execute("DELETE FROM http_metrics WHERE minute < ?", (_utc(cutoff),)).rowcount
