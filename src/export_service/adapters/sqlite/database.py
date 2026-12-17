"""The service's SQLite database: one file under VAR_DIR, in WAL mode."""

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from export_service.adapters.sqlite.migrations import Migration, apply_migrations
from export_service.adapters.sqlite.schema import MIGRATIONS


class Database:
    def __init__(
        self,
        path: Path,
        migrations: Sequence[Migration] = MIGRATIONS,
        busy_timeout_seconds: float = 5.0,
    ) -> None:
        self.path = path
        self.migrations = migrations
        self.busy_timeout_seconds = busy_timeout_seconds

    def connect(self) -> sqlite3.Connection:
        """A new connection in autocommit mode; callers open transactions explicitly."""
        conn = sqlite3.connect(self.path, timeout=self.busy_timeout_seconds, isolation_level=None)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def check(self) -> None:
        """Readiness: the file opens and answers a query."""
        with closing(self.connect()) as conn:
            conn.execute("SELECT 1").fetchone()

    def initialise(self) -> int:
        """Create the file if needed, switch it to WAL and apply pending migrations.

        WAL lets readers carry on while the single writer (the main process) writes.
        Returns the schema version.
        """
        with closing(self.connect()) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            return apply_migrations(conn, self.migrations)
