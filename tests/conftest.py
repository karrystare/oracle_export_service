import os
import tempfile
from datetime import UTC, datetime
from io import BytesIO

import openpyxl

import pytest
from fastapi.testclient import TestClient

from export_service.adapters.fakes.authenticator import FakeAuthenticator
from export_service.adapters.excel.plain_writer import PandasExcelWriter
from export_service.adapters.excel.template_writer import OpenpyxlExcelWriter
from export_service.adapters.fakes.clock import FakeClock
from export_service.adapters.fakes.data_source import FakeDataSource
from export_service.adapters.fakes.disk_space import FakeDiskSpace
from export_service.adapters.fakes.system_monitor import FakeSystemMonitor
from export_service.adapters.json.writer import PandasJsonWriter
from export_service.adapters.security.argon2_hasher import Argon2PasswordHasher
from export_service.config import Settings
from export_service.container import build_container
from export_service.domain.accounts import AccountSource, AccountStatus, NewAccount
from export_service.domain.jobs import ExportRequest, JobStatus
from export_service.main import create_app
from export_service.ports.jobs import WorkerFailed, WorkerStarted
from export_service.worker.export import run_export

_TEMP_VARS = ("TEMP", "TMP", "TMPDIR")

# Connection passwords live only in settings; tests check they never leak.
ORACLE_CONNECTIONS = {
    "DWH": {"dsn": "dwh-host/DWHPDB", "user": "report", "password": "dwh-secret-pw"},
    "CRM": {"dsn": "crm-host/CRMPDB", "user": "report", "password": "crm-secret-pw"},
}

GB = 1024**3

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
        "oracle_connections": ORACLE_CONNECTIONS,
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


# Real argon2id, at a work factor that keeps the suite fast. Production uses argon2-cffi's defaults.
CHEAP_HASHER = Argon2PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)


class InlineJobRunner:
    """Runs Jobs in the test's own thread, when the test says so: the real Export code, made-up rows.

    emit() lets a test play the Worker's part event by event instead.
    """

    def __init__(self, rows: int = 3, columns: int = 4) -> None:
        self.source = FakeDataSource(rows=rows, columns=columns)
        self.disk = FakeDiskSpace(free=1 << 40)
        self.pending: list[ExportRequest] = []
        self.cancelled: list[int] = []
        self.stopped_with_grace: float | None = None
        self._on_event = None

    def start(self, on_event) -> None:
        self._on_event = on_event

    def submit(self, request: ExportRequest) -> None:
        self.pending.append(request)

    def cancel(self, job_id: int) -> bool:
        """A queued Job is dropped at once; for a running one the test plays the Worker's end."""
        for request in self.pending:
            if request.job_id == job_id:
                self.pending.remove(request)
                self.emit(WorkerFailed(job_id, JobStatus.CANCELLED, "Cancelled", "Cancelled before it started."))
                return True
        self.cancelled.append(job_id)
        return True

    def stop(self, grace_seconds: float = 0) -> None:
        self.stopped_with_grace = grace_seconds

    def emit(self, event) -> None:
        if isinstance(event, WorkerStarted):
            # Started by the test: no longer queued.
            self.pending = [request for request in self.pending if request.job_id != event.job_id]
        self._on_event(event)

    def run_all(self) -> None:
        while self.pending:
            request = self.pending.pop(0)
            self.emit(WorkerStarted(request.job_id, pid=os.getpid(), running_jobs=1))
            run_export(request, self.source, OpenpyxlExcelWriter(), PandasExcelWriter(), PandasJsonWriter(), self.emit, 0, disk=self.disk)


@pytest.fixture
def job_runner():
    return InlineJobRunner()


@pytest.fixture
def monitor():
    """A server with 16 GB of RAM, 8 GB of it available."""
    return FakeSystemMonitor(total=16 * GB, available=8 * GB)


@pytest.fixture
def disk():
    """The OUTPUT_DIR drive, as the dashboard sees it."""
    return FakeDiskSpace(free=500 * GB)


@pytest.fixture
def container(settings, clock, directory, job_runner, monitor, disk):
    return build_container(
        settings, clock=clock, authenticator=directory, hasher=CHEAP_HASHER, job_runner=job_runner, monitor=monitor,
        disk=disk,
    )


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


def make_template(*sheets: str) -> bytes:
    """An .xlsx Template with these sheet names (default: Data and Notes)."""
    sheets = sheets or ("Data", "Notes")
    workbook = openpyxl.Workbook()
    workbook.active.title = sheets[0]
    for name in sheets[1:]:
        workbook.create_sheet(name)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
