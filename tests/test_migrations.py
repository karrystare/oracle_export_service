import sqlite3

import pytest

from export_service.adapters.sqlite.migrations import (
    Migration,
    MigrationError,
    apply_migrations,
    current_version,
)


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:", isolation_level=None)
    yield connection
    connection.close()


CREATE_NOTES = Migration(1, "CREATE TABLE notes (body TEXT NOT NULL);")
ADD_AUTHOR = Migration(2, "ALTER TABLE notes ADD COLUMN author TEXT;")


def test_pending_migrations_are_applied_in_order(conn):
    version = apply_migrations(conn, [ADD_AUTHOR, CREATE_NOTES])

    assert version == 2
    conn.execute("INSERT INTO notes (body, author) VALUES ('hello', 'ann')")
    assert conn.execute("SELECT body, author FROM notes").fetchall() == [("hello", "ann")]


def test_applying_the_same_migrations_again_changes_nothing(conn):
    apply_migrations(conn, [CREATE_NOTES, ADD_AUTHOR])
    conn.execute("INSERT INTO notes (body, author) VALUES ('kept', 'ann')")

    version = apply_migrations(conn, [CREATE_NOTES, ADD_AUTHOR])

    assert version == 2
    assert conn.execute("SELECT body FROM notes").fetchall() == [("kept",)]


def test_a_failing_migration_leaves_the_database_as_it_was(conn):
    broken = Migration(2, "CREATE TABLE half_done (x TEXT);\nTHIS IS NOT SQL;")

    with pytest.raises(MigrationError, match="2"):
        apply_migrations(conn, [CREATE_NOTES, broken])

    assert current_version(conn) == 1
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        conn.execute("SELECT * FROM half_done")


def test_a_fixed_migration_applies_after_a_failed_one(conn):
    with pytest.raises(MigrationError):
        apply_migrations(conn, [CREATE_NOTES, Migration(2, "NOT SQL;")])

    assert apply_migrations(conn, [CREATE_NOTES, ADD_AUTHOR]) == 2
