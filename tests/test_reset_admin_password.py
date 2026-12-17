"""A forgotten Local Admin password is reset from the server's console: `run.bat reset-admin-password`."""

import re
from pathlib import Path

import pytest

from conftest import CHEAP_HASHER, INITIAL_PASSWORD, LOCAL_ADMIN, log_in
from export_service import cli
from export_service.cli import main
from export_service.adapters.runtime.clock import SystemClock
from export_service.config import load_settings
from export_service.container import build_container
from export_service.domain.audit import AuditAction
from export_service.services.auth import MIN_PASSWORD_LENGTH, LoginOutcome
from test_login_journey import NEW_PASSWORD, change_password

ROOT = Path(__file__).resolve().parents[1]


def test_a_reset_gives_a_one_time_password_that_must_be_changed_and_the_old_one_stops_working(client, container):
    log_in(client)
    change_password(client)

    one_time = container.auth.reset_local_admin_password()

    assert container.auth.log_in(LOCAL_ADMIN, NEW_PASSWORD).outcome is LoginOutcome.INVALID
    with_one_time = container.auth.log_in(LOCAL_ADMIN, one_time)
    assert with_one_time.outcome is LoginOutcome.SUCCEEDED
    assert with_one_time.account.must_change_password
    client.cookies.clear()
    response = log_in(client, password=one_time)
    assert response.headers["location"] == "/change-password", "the one-time password must be replaced at once"


def test_each_reset_gives_a_new_password_long_enough_to_pass_the_rules(client, container):
    first, second = container.auth.reset_local_admin_password(), container.auth.reset_local_admin_password()

    assert first != second
    assert len(first) >= MIN_PASSWORD_LENGTH and len(second) >= MIN_PASSWORD_LENGTH
    assert container.auth.log_in(LOCAL_ADMIN, first).outcome is LoginOutcome.INVALID


def test_a_reset_is_in_the_audit_log_without_the_password(client, container):
    one_time = container.auth.reset_local_admin_password()

    [entry] = [e for e in container.audit.recent() if e.action is AuditAction.LOCAL_ADMIN_PASSWORD_RESET]
    assert entry.actor_account_id is None and entry.details == {"via": "console"}
    assert one_time not in str(entry)


# The console command -------------------------------------------------------------------------------

@pytest.fixture
def server_env(monkeypatch, var_dir):
    """The settings a real server has in .env, as environment variables. A console command never serves."""
    var_dir.mkdir(parents=True)
    monkeypatch.setattr(cli, "_serve", lambda settings: pytest.fail("the command started the service instead"))
    for name, value in {"VAR_DIR": str(var_dir), "APP_SECRET_KEY": "console-test-secret-key", "AUTH_BACKEND": "fake",
                        "DATA_SOURCE": "fake", "LOCAL_ADMIN_INITIAL_PASSWORD": INITIAL_PASSWORD}.items():
        monkeypatch.setenv(name, value)


def test_the_console_command_prints_a_one_time_password_that_logs_in(server_env, capsys):
    first_start = build_container(load_settings(), clock=SystemClock(), hasher=CHEAP_HASHER)
    first_start.database.initialise()
    first_start.auth.ensure_local_admin()

    with pytest.raises(SystemExit) as finished:
        main(["reset-admin-password"])

    assert finished.value.code == 0
    printed = capsys.readouterr().out
    [one_time] = re.findall(r"^    (\S+)$", printed, re.M)
    assert f'"{LOCAL_ADMIN}"' in printed
    assert first_start.auth.log_in(LOCAL_ADMIN, one_time).outcome is LoginOutcome.SUCCEEDED
    assert first_start.auth.log_in(LOCAL_ADMIN, INITIAL_PASSWORD).outcome is LoginOutcome.INVALID


def test_before_the_first_start_the_command_says_there_is_no_local_admin_yet(server_env, capsys):
    with pytest.raises(SystemExit) as finished:
        main(["reset-admin-password"])

    assert finished.value.code == 1
    assert "start the service once" in capsys.readouterr().err


def test_an_unknown_command_is_refused_with_the_list_of_commands(server_env, capsys):
    with pytest.raises(SystemExit) as finished:
        main(["reset-everything"])

    assert finished.value.code == 2
    assert "reset-admin-password" in capsys.readouterr().err


def test_run_bat_passes_its_arguments_on():
    script = (ROOT / "run.bat").read_text(encoding="utf-8")

    assert '"%~dp0python\\python.exe" -m export_service %*' in script
    assert "uv run --frozen export-service %*" in script
