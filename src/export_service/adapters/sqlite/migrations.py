"""Numbered schema migrations, applied once each, in version order."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass


class MigrationError(RuntimeError):
    """A migration failed; the database is left at the version before it."""


@dataclass(frozen=True)
class Migration:
    version: int
    sql: str


def current_version(conn: sqlite3.Connection) -> int:
    _ensure_version_table(conn)
    return conn.execute("SELECT version FROM schema_version").fetchone()[0]


def apply_migrations(conn: sqlite3.Connection, migrations: Sequence[Migration]) -> int:
    """Apply every migration newer than the database's version. Returns the resulting version."""
    version = current_version(conn)
    for migration in sorted(migrations, key=lambda m: m.version):
        if migration.version <= version:
            continue
        try:
            conn.executescript(
                f"BEGIN;\n{migration.sql}\n"
                f"UPDATE schema_version SET version = {int(migration.version)};\nCOMMIT;"
            )
        except sqlite3.Error as error:
            # SQLite DDL is transactional, so this undoes everything the migration did.
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise MigrationError(f"Migration {migration.version} failed: {error}") from error
        version = migration.version
    return version


def _ensure_version_table(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version (version) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM schema_version)")
