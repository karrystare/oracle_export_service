import logging
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import psutil
import pytest
from conftest import make_settings
from fastapi.testclient import TestClient

from export_service.adapters.sqlite.migrations import current_version
from export_service.adapters.sqlite.schema import MIGRATIONS
from export_service.config import Settings, SettingsInvalid, load_settings, settings_problems, uvicorn_options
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


# Settings refused up front ---------------------------------------------------------------------------

REQUIRED_ENV = ("APP_SECRET_KEY", "LDAP_URL", "LDAP_USER_DN_TEMPLATE", "LDAP_BIND_DN", "LDAP_BIND_PASSWORD",
                "LDAP_BASE_DN", "ORACLE_CONNECTIONS", "AUTH_BACKEND", "DATA_SOURCE", "SSL_CERTFILE", "SSL_KEYFILE")


@pytest.fixture
def bare_environment(monkeypatch):
    for name in REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)


def test_every_missing_setting_is_named_at_once(var_dir, bare_environment):
    with pytest.raises(ValueError) as refused:
        Settings(_env_file=None, var_dir=var_dir)

    message = settings_problems(refused.value)
    for problem in ("APP_SECRET_KEY is required", "LDAP_URL is required", "ORACLE_CONNECTIONS is required"):
        assert problem in message


def test_a_blank_or_short_secret_key_is_refused(var_dir):
    for key in ("", "too-short"):
        with pytest.raises(ValueError, match="APP_SECRET_KEY"):
            make_settings(var_dir, app_secret_key=key)


def test_a_certificate_needs_its_key(var_dir, tmp_path):
    cert = tmp_path / "server.crt"
    cert.write_text("not checked here")
    with pytest.raises(ValueError, match="SSL_KEYFILE"):
        make_settings(var_dir, ssl_certfile=cert)


def test_type_errors_name_the_setting_too(var_dir, bare_environment):
    with pytest.raises(ValueError) as refused:
        make_settings(var_dir, worker_max=99)

    assert "WORKER_MAX" in settings_problems(refused.value)


def test_a_bad_value_does_not_hide_the_missing_settings(var_dir, bare_environment):
    with pytest.raises(SettingsInvalid) as refused:
        load_settings(_env_file=None, var_dir=var_dir, worker_max=99)

    message = str(refused.value)
    for problem in ("WORKER_MAX:", "APP_SECRET_KEY is required", "LDAP_URL is required", "ORACLE_CONNECTIONS is required"):
        assert problem in message
    assert load_settings(_env_file=None, var_dir=var_dir, app_secret_key="k" * 20, auth_backend="fake",
                         data_source="fake").worker_max == 4


# HTTPS and proxies -------------------------------------------------------------------------------------

def test_without_tls_or_a_trusted_proxy_startup_warns_loudly(settings, caplog):
    with caplog.at_level(logging.WARNING, logger="export_service"):
        start_app(settings)

    [warning] = [r for r in caplog.records if "SSL_CERTFILE" in r.getMessage()]
    assert warning.levelno == logging.WARNING
    assert "TRUST_PROXY_HEADERS" in warning.getMessage() and "clear text" in warning.getMessage()


def test_behind_a_trusted_proxy_there_is_no_tls_warning(var_dir, caplog):
    with caplog.at_level(logging.WARNING, logger="export_service"):
        start_app(make_settings(var_dir, trust_proxy_headers=True))

    assert not [r for r in caplog.records if "SSL_CERTFILE" in r.getMessage()]


def test_proxy_headers_are_honoured_only_when_trusted(var_dir):
    assert uvicorn_options(make_settings(var_dir))["proxy_headers"] is False
    trusted = uvicorn_options(make_settings(var_dir, trust_proxy_headers=True, forwarded_allow_ips="10.0.0.5"))
    assert (trusted["proxy_headers"], trusted["forwarded_allow_ips"]) == (True, "10.0.0.5")


def test_uvicorn_serves_https_when_a_certificate_and_key_are_set(var_dir, tmp_path):
    cert, key = tmp_path / "server.crt", tmp_path / "server.key"
    cert.write_text("cert")
    key.write_text("key")

    options = uvicorn_options(make_settings(var_dir, ssl_certfile=cert, ssl_keyfile=key, port=8443))

    assert (options["ssl_certfile"], options["ssl_keyfile"], options["port"]) == (str(cert), str(key), 8443)
    assert "ssl_certfile" not in uvicorn_options(make_settings(var_dir))


def test_a_certificate_that_is_not_there_is_refused(var_dir, tmp_path):
    with pytest.raises(ValueError, match="no file"):
        make_settings(var_dir, ssl_certfile=tmp_path / "missing.crt", ssl_keyfile=tmp_path / "missing.key")


# Memory Ballast: RAM held on purpose, to simulate a busy server ---------------------------------------

MiB = 1024**2


def working_set() -> int:
    """This process's memory as Task Manager shows it."""
    return psutil.Process().memory_info().rss


def test_memory_ballast_is_off_by_default_and_takes_a_size_with_units(var_dir):
    assert make_settings(var_dir).memory_ballast == 0
    assert make_settings(var_dir, memory_ballast="512MiB").memory_ballast == 512 * MiB
    with pytest.raises(ValueError):
        make_settings(var_dir, memory_ballast="-1GiB")


def test_while_serving_the_service_holds_its_memory_ballast_and_lets_go_at_shutdown(var_dir):
    ballast = 256 * MiB
    before = working_set()
    with TestClient(create_app(make_settings(var_dir, memory_ballast=ballast))):
        serving = working_set()
    stopped = working_set()

    assert serving - before > 0.9 * ballast
    assert serving - stopped > 0.9 * ballast


def test_a_memory_ballast_is_announced_at_startup(var_dir, caplog):
    with caplog.at_level(logging.WARNING, logger="export_service"):
        start_app(make_settings(var_dir, memory_ballast="1MiB"))

    [warning] = [r for r in caplog.records if "MEMORY_BALLAST" in r.getMessage()]
    assert warning.levelno == logging.WARNING
    assert "1.0MiB" in warning.getMessage()


def test_without_a_memory_ballast_nothing_is_announced(settings, caplog):
    with caplog.at_level(logging.WARNING, logger="export_service"):
        start_app(settings)

    assert not [r for r in caplog.records if "MEMORY_BALLAST" in r.getMessage()]


def test_a_memory_ballast_the_server_cannot_give_stops_startup_with_a_clear_error(var_dir, caplog):
    with caplog.at_level(logging.ERROR, logger="export_service"), pytest.raises(MemoryError):
        start_app(make_settings(var_dir, memory_ballast="1PiB"))

    [error] = [r for r in caplog.records if "MEMORY_BALLAST" in r.getMessage()]
    assert error.levelno == logging.ERROR
    assert "1.0PiB" in error.getMessage()
