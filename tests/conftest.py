import os
import tempfile
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from export_service.adapters.fakes.authenticator import FakeAuthenticator
from export_service.adapters.fakes.clock import FakeClock
from export_service.config import Settings
from export_service.container import build_container
from export_service.domain.accounts import AccountSource, AccountStatus, NewAccount
from export_service.main import create_app

_TEMP_VARS = ("TEMP", "TMP", "TMPDIR")

LOCAL_ADMIN = "admin"
INITIAL_PASSWORD = "initial-pass-123"
NEW_PASSWORD = "a-much-better-passphrase"


@pytest.fixture(autouse=True)
def _restore_process_temp(monkeypatch):
    """App startup rewrites the process temp settings; put them back after each test."""
    for name in _TEMP_VARS:
        original = os.environ.get(name)
        monkeypatch.setenv(name, original if original is not None else "unset")
        if original is None:
            monkeypatch.delenv(name)
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)


@pytest.fixture
def var_dir(tmp_path):
    return tmp_path / "var"


def make_settings(var_dir, **overrides):
    values = {
        "var_dir": var_dir,
        "app_secret_key": "test-secret-key-not-for-production",
        "local_admin_username": LOCAL_ADMIN,
        "local_admin_initial_password": INITIAL_PASSWORD,
        # TestClient talks plain http, and an http client never sends a Secure cookie back.
        "session_cookie_secure": False,
        "auth_backend": "fake",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def settings(var_dir):
    return make_settings(var_dir)


@pytest.fixture
def clock():
    return FakeClock(datetime(2026, 12, 17, 9, 0, tzinfo=UTC))


# People the fake LDAP directory knows: username -> (password, display name, email).
DIRECTORY = {
    "jdoe": ("jdoe-pass", "Jane Doe", "jane@corp.example"),
    "jsmith": ("jsmith-pass", None, None),
}


@pytest.fixture
def directory():
    return FakeAuthenticator(DIRECTORY)


@pytest.fixture
def container(settings, clock, directory):
    return build_container(settings, clock=clock, authenticator=directory)


@pytest.fixture
def client(settings, container):
    with TestClient(create_app(settings, container)) as test_client:
        yield test_client


def log_in(client, username=LOCAL_ADMIN, password=INITIAL_PASSWORD):
    return client.post(
        "/login", data={"username": username, "password": password}, follow_redirects=False
    )


def add_ldap_account(container, clock, role, username="jdoe", display_name=None, status=AccountStatus.APPROVED):
    """An LDAP Account added straight to the store; give it a session with act_as."""
    return container.accounts.add(
        NewAccount(
            username=username,
            source=AccountSource.LDAP,
            status=status,
            role=role,
            display_name=display_name,
        ),
        created_at=clock.now(),
    )


def act_as(client, container, account):
    client.cookies.set("session", container.sessions.issue(account.id))


def another_browser(client):
    """A second client on the same running app, with its own cookies."""
    return TestClient(client.app)
