"""Rows from Oracle in thick mode, fetched in full into a DataFrame. The connection is closed
before the rows are handed over, so no Oracle session stays open while the Outputs are built.

Two ways to fetch (ORACLE_FETCH_METHOD):
- read_sql: pandas reads a DB-API cursor, row tuples first, the plain pandas way;
- arrow: oracledb fetches into Arrow columns (fetch_df_all), converted to pandas. Less memory.
"""

import os
import re
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from types import ModuleType
from typing import Literal
import warnings

import oracledb
import pandas as pd
import pyarrow as pa

from export_service.ports.building import SessionEnded

FetchMethod = Literal["read_sql", "arrow"]

# Oracle ended the session: killed, a profile limit (CPU, idle, connect time), or the link dropped.
SESSION_ENDED = {"ORA-00028", "ORA-02392", "ORA-02396", "ORA-03113", "ORA-03135", "DPI-1080", "DPY-4011"}
# Worth another try when connecting: the listener or the network didn't answer.
NETWORK = {
    "ORA-03113", "ORA-03135", "ORA-12170", "ORA-12537", "ORA-12541", "ORA-12543", "ORA-12545", "ORA-12547",
    "ORA-12560", "DPI-1080", "DPY-4011", "DPY-6005",
}
# The Instant Client couldn't be loaded.
CLIENT_MISSING = {"DPI-1047"}

_CODE = re.compile(r"\b(ORA|DPI|DPY)-(\d{1,5})\b")
# A Ramp Step's row limit. Starts with a letter, as Oracle bind names must; unlikely to clash with a Parameter.
ROW_LIMIT_BIND = "ramp__row_limit"


class OracleClientUnavailable(RuntimeError):
    """The Oracle Instant Client isn't installed where the service looks, or won't load."""


class OracleUnreachable(ConnectionError):
    """Oracle didn't answer, even after retrying."""


def oracle_code(error: BaseException) -> str | None:
    """The error's code, like ORA-03113, from the error or what it was raised from."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        full_code = getattr(error.args[0], "full_code", None) if error.args else None
        if full_code:
            return full_code
        match = _CODE.search(str(error))
        if match:
            prefix, number = match.groups()
            return f"{prefix}-{number.zfill(5) if prefix == 'ORA' else number}"
        error = error.__cause__ or error.__context__
    return None


def first_line(error: BaseException) -> str:
    """oracledb messages end with a help link on a line of its own."""
    return str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__


def explain_client_error(error: BaseException, lib_dir: str | None, oci_found: bool) -> str | None:
    """A message an operator can act on, if the error means the Instant Client couldn't load."""
    if oracle_code(error) not in CLIENT_MISSING:
        return None
    where = f" in {lib_dir}" if lib_dir else " on PATH"
    if oci_found:
        return (f"The Oracle Instant Client{where} is there but Windows couldn't load it. Usually the "
                "Microsoft Visual C++ Redistributable (x64) it needs is missing: install the version named in "
                f"the Instant Client's README. ({first_line(error)})")
    return (f"The Oracle Instant Client (64-bit) wasn't found{where}. Install it and set ORACLE_CLIENT_LIB_DIR "
            f"to its folder, or add that folder to PATH. ({first_line(error)})")


def _oci_found(lib_dir: str | None) -> bool:
    folders = [lib_dir] if lib_dir else os.environ.get("PATH", "").split(os.pathsep)
    return any(folder and Path(folder, "oci.dll").is_file() for folder in folders)


class OracleClient:
    """The oracledb driver in thick mode: set up once per process, connections retried on network errors."""

    def __init__(
        self,
        lib_dir: str | None = None,
        arraysize: int = 5000,
        driver: ModuleType | object = oracledb,
        sleep: Callable[[float], None] = time.sleep,
        connect_attempts: int = 3,
        backoff_seconds: float = 1.0,
    ) -> None:
        self._lib_dir = lib_dir
        self._arraysize = arraysize
        self._driver = driver
        self._sleep = sleep
        self._connect_attempts = max(1, connect_attempts)
        self._backoff_seconds = backoff_seconds
        self._ready = False

    def connect(self, dsn: str, user: str, password: str):
        self._set_up()
        for attempt in range(1, self._connect_attempts + 1):
            try:
                return self._driver.connect(user=user, password=password, dsn=dsn)
            except Exception as error:
                if oracle_code(error) not in NETWORK:
                    raise
                if attempt == self._connect_attempts:
                    raise OracleUnreachable(
                        f"Oracle didn't answer after {attempt} tries: {first_line(error)}") from error
                self._sleep(self._backoff_seconds * 2 ** (attempt - 1))

    def ping(self, dsn: str, user: str, password: str) -> None:
        """Connect and run SELECT 1 FROM dual; raises if Oracle can't be reached."""
        with closing(self.connect(dsn, user, password)) as connection:
            cursor = connection.cursor()
            try:
                cursor.execute("SELECT 1 FROM dual")
                cursor.fetchall()
            finally:
                cursor.close()

    def _set_up(self) -> None:
        if self._ready:
            return
        try:
            self._driver.init_oracle_client(lib_dir=self._lib_dir)
        except Exception as error:
            message = explain_client_error(error, self._lib_dir, _oci_found(self._lib_dir))
            if message:
                raise OracleClientUnavailable(message) from error
            raise
        # LOBs come back as plain str/bytes, so no LOB locator outlives the fetch.
        self._driver.defaults.fetch_lobs = False
        self._driver.defaults.arraysize = self._arraysize
        self._ready = True


def limit_rows(sql: str, params: dict, row_limit: int) -> tuple[str, dict]:
    """The first row_limit rows of the query. ROWNUM works on every Oracle version."""
    body = sql.rstrip().rstrip(";").rstrip()
    return f"SELECT * FROM (\n{body}\n) WHERE ROWNUM <= :{ROW_LIMIT_BIND}", {**params, ROW_LIMIT_BIND: row_limit}


class OracleDataSource:
    def __init__(self, client: OracleClient, connection_name: str | None, dsn: str | None, user: str | None,
                 password: str | None, fetch_method: FetchMethod = "read_sql") -> None:
        if not (dsn and user and password):
            raise ValueError(f"Connection {connection_name!r} is not set up in ORACLE_CONNECTIONS.")
        self._client = client
        self._dsn = dsn
        self._user = user
        self._password = password
        self.method = fetch_method

    def fetch(self, sql: str, params: dict[str, str], row_limit: int | None = None) -> pd.DataFrame:
        if row_limit is not None:
            sql, params = limit_rows(sql, params, row_limit)
        connection = self._client.connect(self._dsn, self._user, self._password)
        started = time.monotonic()
        try:
            with closing(connection):
                return self._arrow(connection, sql, params) if self.method == "arrow" else self._read_sql(
                    connection, sql, params)
        except Exception as error:
            if oracle_code(error) in SESSION_ENDED:
                raise SessionEnded(time.monotonic() - started, first_line(error)) from error
            raise

    @staticmethod
    def _read_sql(connection, sql: str, params: dict[str, str]) -> pd.DataFrame:
        with warnings.catch_warnings():
            # pandas reads through a plain DB-API connection here, on purpose: no SQLAlchemy.
            warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy", category=UserWarning)
            return pd.read_sql(sql, connection, params=params)

    @staticmethod
    def _arrow(connection, sql: str, params: dict[str, str]) -> pd.DataFrame:
        table = pa.table(connection.fetch_df_all(statement=sql, parameters=params))
        # Hand each Arrow column's memory back as it's converted, so the peak isn't two full copies.
        frame = table.to_pandas(split_blocks=True, self_destruct=True)
        del table
        return frame
