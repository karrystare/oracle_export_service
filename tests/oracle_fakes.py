"""A stand-in for the oracledb module: the calls the Oracle adapter makes, nothing more."""

from types import SimpleNamespace

import oracledb
import pyarrow as pa

ROWS = [(1, "Ana"), (2, "Bo")]
COLUMNS = ["ID", "NAME"]


def ora(message: str) -> oracledb.DatabaseError:
    return oracledb.DatabaseError(message)


class FakeCursor:
    def __init__(self, connection):
        self._connection = connection
        self.description = None

    def execute(self, sql, params=None):
        self._connection.executed.append((sql, params))
        if self._connection.execute_error:
            raise self._connection.execute_error
        self.description = [(name,) for name in COLUMNS]

    def fetchall(self):
        if self._connection.fetch_error:
            raise self._connection.fetch_error
        return list(ROWS)

    def close(self):
        pass


class FakeConnection:
    def __init__(self, driver):
        self.driver = driver
        self.executed = []
        self.execute_error = driver.execute_error
        self.fetch_error = driver.fetch_error
        self.closed = False
        self.used = []  # which driver API fetched the rows

    def cursor(self):
        self.used.append("cursor")
        return FakeCursor(self)

    def fetch_df_all(self, statement, parameters=None, arraysize=None):
        self.used.append("fetch_df_all")
        self.executed.append((statement, parameters))
        if self.fetch_error:
            raise self.fetch_error
        return pa.table({name: [row[i] for row in ROWS] for i, name in enumerate(COLUMNS)})

    def rollback(self):
        pass

    def close(self):
        self.closed = True


class FakeOracle:
    """Stands in for the oracledb module: the calls the adapter makes, nothing more."""

    def __init__(self, connect_errors=(), execute_error=None, fetch_error=None, client_error=None):
        self.defaults = SimpleNamespace(fetch_lobs=True, arraysize=100)
        self.connect_errors = list(connect_errors)
        self.execute_error = execute_error
        self.fetch_error = fetch_error
        self.client_error = client_error
        self.client_inits = []
        self.connects = []
        self.connections = []

    def init_oracle_client(self, lib_dir=None):
        self.client_inits.append(lib_dir)
        if self.client_error:
            raise self.client_error

    def connect(self, user, password, dsn):
        self.connects.append((user, dsn))
        if self.connect_errors:
            raise self.connect_errors.pop(0)
        connection = FakeConnection(self)
        self.connections.append(connection)
        return connection
