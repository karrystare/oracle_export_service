import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from export_service.adapters.sqlite.database import Database
from export_service.adapters.sqlite.migrations import Migration, current_version
from export_service.container import build_container
from export_service.main import create_app


def start_app(settings):
    """Run the app's startup and shutdown once."""
    with TestClient(create_app(settings)):
        pass


def test_startup_creates_runtime_folders(settings, var_dir):
    start_app(settings)

    assert (var_dir / "outputs").is_dir()
    assert (var_dir / "logs").is_dir()
    assert (var_dir / "tmp").is_dir()


def test_startup_empties_the_temp_folder(settings, var_dir):
    leftovers = var_dir / "tmp" / "old-run"
    leftovers.mkdir(parents=True)
    (leftovers / "scratch.bin").write_bytes(b"left behind")
    (var_dir / "tmp" / "stray.txt").write_text("left behind")

    start_app(settings)

    assert list((var_dir / "tmp").iterdir()) == []


def test_startup_points_all_temp_settings_at_var_tmp(settings, var_dir):
    start_app(settings)

    local_tmp = (var_dir / "tmp").resolve()
    assert Path(os.environ["TEMP"]) == local_tmp
    assert Path(os.environ["TMP"]) == local_tmp
    assert Path(os.environ["TMPDIR"]) == local_tmp
    assert Path(tempfile.gettempdir()) == local_tmp


def test_startup_creates_the_database_in_wal_mode(settings, var_dir):
    start_app(settings)

    database = var_dir / "app.db"
    assert database.is_file()
    with sqlite3.connect(database) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_startup_brings_the_database_up_to_the_latest_migration(settings, var_dir):
    container = build_container(settings)
    container.database = Database(
        container.paths.database_file,
        migrations=[Migration(1, "CREATE TABLE probe (x TEXT);")],
    )

    with TestClient(create_app(settings, container)):
        pass

    with closing(sqlite3.connect(var_dir / "app.db")) as conn:
        assert current_version(conn) == 1
