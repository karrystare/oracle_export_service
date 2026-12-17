"""GET /health/ready: can the service reach what it needs? SQLite, each Oracle connection, LDAP."""

import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import CHEAP_HASHER, act_as, add_ldap_account, make_settings
from export_service.adapters.oracle.data_source import OracleClient
from export_service.container import build_container
from export_service.domain.accounts import Role
from export_service.main import create_app
from export_service.ports.health import HealthCheck
from export_service.services.readiness import ReadinessService
from oracle_fakes import FakeOracle, ora

MISSING_CLIENT = ora('DPI-1047: Cannot locate a 64-bit Oracle Client library: "The specified module could not be found"')


@pytest.fixture
def oracle():
    return FakeOracle()


@pytest.fixture
def ready_client(var_dir, clock, directory, oracle):
    settings = make_settings(var_dir)  # Oracle connections DWH and CRM; AUTH_BACKEND=fake
    container = build_container(settings, clock=clock, authenticator=directory, hasher=CHEAP_HASHER,
                                oracle_client=OracleClient(driver=oracle, sleep=lambda seconds: None))
    with TestClient(create_app(settings, container)) as client:
        client.container = container
        yield client


def test_ready_when_sqlite_and_every_oracle_connection_answer(ready_client, oracle):
    response = ready_client.get("/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert [(check["name"], check["status"]) for check in body["checks"]] == [
        ("sqlite", "ok"), ("oracle:DWH", "ok"), ("oracle:CRM", "ok")]
    assert all(isinstance(check["ms"], int) for check in body["checks"])
    assert sorted(oracle.connects) == [("report", "crm-host/CRMPDB"), ("report", "dwh-host/DWHPDB")]
    assert all(connection.executed == [("SELECT 1 FROM dual", None)] for connection in oracle.connections)


def test_not_ready_when_oracle_cannot_be_reached_and_only_admins_see_why(ready_client, oracle, clock):
    oracle.client_error = MISSING_CLIENT

    anonymous = ready_client.get("/health/ready")
    assert anonymous.status_code == 503
    assert anonymous.json()["status"] == "failing"
    failed = anonymous.json()["checks"][1]
    assert (failed["name"], failed["status"]) == ("oracle:DWH", "failed")
    assert "ORACLE_CLIENT_LIB_DIR" not in anonymous.text

    admin = add_ldap_account(ready_client.container, clock, Role.ADMIN, username="ana")
    act_as(ready_client, ready_client.container, admin)
    detail = ready_client.get("/health/ready").json()["checks"][1]["detail"]
    assert "Oracle Instant Client" in detail and "ORACLE_CLIENT_LIB_DIR" in detail


def test_results_are_kept_for_15_seconds_so_oracle_is_not_hammered(ready_client, oracle, clock):
    ready_client.get("/health/ready")
    ready_client.get("/health/ready")
    assert len(oracle.connects) == 2  # one per connection

    clock.advance(timedelta(seconds=16))
    ready_client.get("/health/ready")
    assert len(oracle.connects) == 4


def test_demo_mode_checks_no_oracle(var_dir, clock, directory):
    settings = make_settings(var_dir, data_source="fake")
    with TestClient(create_app(settings, build_container(settings, clock=clock, authenticator=directory,
                                                         hasher=CHEAP_HASHER))) as client:
        assert [check["name"] for check in client.get("/health/ready").json()["checks"]] == ["sqlite"]


def test_a_check_that_hangs_is_reported_as_failed_without_holding_up_the_rest(clock):
    readiness = ReadinessService(
        [HealthCheck("slow", lambda: time.sleep(3)), HealthCheck("quick", lambda: None)], clock, timeout_seconds=0.2)

    started = time.monotonic()
    report = readiness.report()

    assert time.monotonic() - started < 1.5
    assert not report.ok
    slow, quick = report.checks
    assert (slow.ok, slow.detail) == (False, "No answer within 0.2 s.")
    assert quick.ok
