"""Rows from Oracle in thick mode, fetched in full into a DataFrame. The connection is closed
before the rows are handed over, so no Oracle session stays open while the Outputs are built."""

import warnings
from contextlib import closing

import oracledb
import pandas as pd

_thick_mode_ready = False


def _use_thick_mode(lib_dir: str | None) -> None:
    global _thick_mode_ready
    if not _thick_mode_ready:
        oracledb.init_oracle_client(lib_dir=lib_dir)
        # LOBs come back as plain str/bytes, so no LOB locator outlives the fetch.
        oracledb.defaults.fetch_lobs = False
        _thick_mode_ready = True


class OracleDataSource:
    method = "read_sql"

    def __init__(self, connection_name: str | None, dsn: str | None, user: str | None, password: str | None,
                 lib_dir: str | None = None) -> None:
        if not (dsn and user and password):
            raise ValueError(f"Connection {connection_name!r} is not set up in ORACLE_CONNECTIONS.")
        self._dsn = dsn
        self._user = user
        self._password = password
        self._lib_dir = lib_dir

    def fetch(self, sql: str, params: dict[str, str], row_limit: int | None = None) -> pd.DataFrame:
        if row_limit is not None:
            raise NotImplementedError("Row limits arrive with Ramp Tests.")
        _use_thick_mode(self._lib_dir)
        with closing(oracledb.connect(user=self._user, password=self._password, dsn=self._dsn)) as connection:
            with warnings.catch_warnings():
                # pandas reads through a plain DB-API connection here, on purpose: no SQLAlchemy.
                warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy", category=UserWarning)
                return pd.read_sql(sql, connection, params=params)
