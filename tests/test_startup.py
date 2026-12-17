import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient

from export_service.adapters.sqlite.migrations import current_version
from export_service.adapters.sqlite.schema import MIGRATIONS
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
    start_app(settings)

    with closing(sqlite3.connect(var_dir / "app.db")) as conn:
        assert current_version(conn) == MIGRATIONS[-1].version


@pytest.mark.parametrize(
    "ldap",
    [{}, {"ldap_url": "ldap://dc.corp"}, {"ldap_url": "ldap://dc.corp", "ldap_bind_dn": "cn=svc"}],
    ids=["no-url", "no-way-to-find-people", "search-half-configured"],
)
def test_ldap_settings_must_say_how_to_find_people(var_dir, ldap):
    with pytest.raises(ValueError, match="LDAP_"):
        make_settings(var_dir, auth_backend="ldap", **ldap)


@pytest.mark.parametrize(
    "ldap",
    [
        {"ldap_user_dn_template": "cn={username},ou=people,dc=corp"},
        {"ldap_bind_dn": "cn=svc", "ldap_bind_password": "x", "ldap_base_dn": "dc=corp"},
    ],
    ids=["direct-bind", "search-then-bind"],
)
def test_either_ldap_login_method_is_accepted(var_dir, ldap):
    assert make_settings(var_dir, auth_backend="ldap", ldap_url="ldap://dc.corp", **ldap).auth_backend == "ldap"


def test_the_schedule_time_zone_must_be_a_real_one(var_dir):
    with pytest.raises(ValueError, match="isn't a time zone"):
        make_settings(var_dir, schedule_timezone="Mars/Olympus_Mons")

    assert str(make_settings(var_dir, schedule_timezone="Asia/Bangkok").schedule_zone) == "Asia/Bangkok"
    assert make_settings(var_dir).schedule_zone is not None, "blank means this server's own zone"


def test_startup_clears_leftover_output_files(settings, var_dir):
    leftover = var_dir / "outputs" / "3" / "job-12.xlsx.partial"
    leftover.parent.mkdir(parents=True)
    leftover.write_bytes(b"from a run cut off mid-swap")

    start_app(settings)

    assert not leftover.exists()
