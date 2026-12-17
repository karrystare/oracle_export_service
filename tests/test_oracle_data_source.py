"""The Oracle adapter, with a stand-in for the oracledb driver. Thick mode against a real database is
checked by hand (docs/manual-checks.md)."""

import oracledb
import pytest

from export_service.adapters.oracle.data_source import (
    OracleClient,
    OracleClientUnavailable,
    OracleDataSource,
    OracleUnreachable,
    explain_client_error,
)
from export_service.ports.building import SessionEnded
from oracle_fakes import FakeOracle, ora

@pytest.fixture
def sleeps():
    return []


def client_for(driver, sleeps, **options):
    return OracleClient(lib_dir=r"C:\oracle\ic", driver=driver, sleep=sleeps.append, **options)


def source(driver, sleeps, fetch_method="read_sql", **options):
    return OracleDataSource(client_for(driver, sleeps, **options), "DWH", dsn="db:1521/DWH", user="app",
                            password="secret", fetch_method=fetch_method)


@pytest.mark.parametrize("method", ["read_sql", "arrow"])
def test_both_fetch_methods_give_the_same_rows_and_close_the_connection(method, sleeps):
    driver = FakeOracle()
    data = source(driver, sleeps, fetch_method=method)

    frame = data.fetch("select id, name from t where period = :period", {"period": "2026-01"})

    assert frame.to_dict("records") == [{"ID": 1, "NAME": "Ana"}, {"ID": 2, "NAME": "Bo"}]
    assert data.method == method
    [connection] = driver.connections
    assert connection.used == [{"read_sql": "cursor", "arrow": "fetch_df_all"}[method]]
    assert connection.executed == [("select id, name from t where period = :period", {"period": "2026-01"})]
    assert connection.closed


def test_thick_mode_is_set_up_once_with_lobs_as_values_and_the_arraysize(sleeps):
    driver = FakeOracle()
    data = source(driver, sleeps, arraysize=5000)

    data.fetch("select 1 from dual", {})
    data.fetch("select 1 from dual", {})

    assert driver.client_inits == [r"C:\oracle\ic"]
    assert (driver.defaults.fetch_lobs, driver.defaults.arraysize) == (False, 5000)


@pytest.mark.parametrize("code", ["ORA-00028", "ORA-02392", "ORA-02396", "ORA-03113", "ORA-03135"])
@pytest.mark.parametrize("method", ["read_sql", "arrow"])
def test_oracle_ending_the_session_during_the_fetch_is_reported_as_such(code, method, sleeps):
    driver = FakeOracle(fetch_error=ora(f"{code}: the session ended\nHelp: https://docs.oracle.com/error-help/"))

    with pytest.raises(SessionEnded) as ended:
        source(driver, sleeps, fetch_method=method).fetch("select * from big", {})

    assert ended.value.detail == f"{code}: the session ended"
    assert ended.value.after_seconds >= 0
    assert driver.connections[0].closed
    assert len(driver.connects) == 1


def test_a_sql_error_is_not_retried_and_keeps_the_ora_message(sleeps):
    error = ora("ORA-00942: table or view does not exist")
    driver = FakeOracle(execute_error=error)

    with pytest.raises(oracledb.DatabaseError) as raised:
        source(driver, sleeps).fetch("select * from missing", {})

    assert raised.value is error
    assert (len(driver.connects), sleeps) == (1, [])


def test_a_network_error_when_connecting_is_retried_with_backoff(sleeps):
    driver = FakeOracle(connect_errors=[ora("ORA-12541: TNS:no listener"), ora("ORA-12170: TNS:Connect timeout occurred")])

    frame = source(driver, sleeps, backoff_seconds=1.0).fetch("select 1 from dual", {})

    assert len(frame) == 2
    assert (len(driver.connects), sleeps) == (3, [1.0, 2.0])


def test_connecting_gives_up_after_three_tries(sleeps):
    driver = FakeOracle(connect_errors=[ora("ORA-12541: TNS:no listener")] * 5)

    with pytest.raises(OracleUnreachable) as raised:
        source(driver, sleeps).fetch("select 1 from dual", {})

    assert len(driver.connects) == 3
    assert "3 tries" in str(raised.value) and "ORA-12541" in str(raised.value)


def test_wrong_credentials_are_not_retried(sleeps):
    driver = FakeOracle(connect_errors=[ora("ORA-01017: invalid credential or not authorized; logon denied")])

    with pytest.raises(oracledb.DatabaseError, match="ORA-01017"):
        source(driver, sleeps).fetch("select 1 from dual", {})
    assert len(driver.connects) == 1


def test_a_missing_instant_client_is_explained(sleeps):
    driver = FakeOracle(client_error=ora('DPI-1047: Cannot locate a 64-bit Oracle Client library: "The specified module could not be found"'))

    with pytest.raises(OracleClientUnavailable, match="ORACLE_CLIENT_LIB_DIR"):
        source(driver, sleeps).fetch("select 1 from dual", {})
    assert driver.connects == []


def test_the_two_reasons_an_instant_client_will_not_load():
    error = ora('DPI-1047: Cannot locate a 64-bit Oracle Client library: "The specified module could not be found"')

    missing = explain_client_error(error, lib_dir=r"C:\oracle\ic", oci_found=False)
    no_runtime = explain_client_error(error, lib_dir=r"C:\oracle\ic", oci_found=True)

    assert "wasn't found" in missing and r"C:\oracle\ic" in missing and "ORACLE_CLIENT_LIB_DIR" in missing
    assert "Visual C++" in no_runtime and r"C:\oracle\ic" in no_runtime
    assert explain_client_error(ora("ORA-00942: table or view does not exist"), None, False) is None


def test_ping_connects_and_asks_for_one_row_from_dual(sleeps):
    driver = FakeOracle()

    client_for(driver, sleeps).ping(dsn="db:1521/DWH", user="app", password="secret")

    [connection] = driver.connections
    assert connection.executed == [("SELECT 1 FROM dual", None)]
    assert connection.closed


@pytest.mark.parametrize("method", ["read_sql", "arrow"])
def test_a_row_limit_wraps_the_sql_with_rownum(method, sleeps):
    driver = FakeOracle()

    source(driver, sleeps, fetch_method=method).fetch(
        "select * from gl -- every row\nwhere period = :period;\n", {"period": "2026-01"}, row_limit=250_000)

    [(sql, params)] = driver.connections[0].executed
    # On its own line, so a comment at the end of the SQL can't swallow the closing bracket.
    assert sql == "SELECT * FROM (\nselect * from gl -- every row\nwhere period = :period\n) WHERE ROWNUM <= :ramp__row_limit"
    assert params == {"period": "2026-01", "ramp__row_limit": 250_000}
