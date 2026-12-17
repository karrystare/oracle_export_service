"""A DataSource that makes up rows, for demo mode and tests: no Oracle needed.

The columns cycle through number, text, amount (with nulls) and timestamp, so memory behaves
roughly like a real table of that shape.

Hints in the SQL make a run misbehave on purpose, in the order given, before the rows are made:

    -- fake: hold 800MB      allocate and keep that much memory for the rest of the run
    -- fake: sleep 30        wait that many seconds
    -- fake: memory_error    raise MemoryError
    -- fake: exit 3          end the process at once with that exit code, reporting nothing
"""

import os
import re
import time

import numpy as np
import pandas as pd

_HINT = re.compile(r"--\s*fake:\s*(\w+)[ \t]*([^\n]*)")
_MEGABYTES = re.compile(r"(\d+)\s*MB", re.IGNORECASE)


class FakeDataSource:
    method = "fake"

    def __init__(self, rows: int, columns: int) -> None:
        self.rows = rows
        self.columns = columns
        self._held: list[bytearray] = []

    def fetch(self, sql: str, params: dict[str, str], row_limit: int | None = None) -> pd.DataFrame:
        for name, argument in _HINT.findall(sql):
            self._act(name.lower(), argument.strip())
        count = self.rows if row_limit is None else min(self.rows, row_limit)
        numbers = np.arange(1, count + 1, dtype=np.int64)
        makers = (
            lambda: numbers,
            lambda: "Customer " + pd.Series(numbers % 9973).astype(str),
            lambda: pd.Series(np.where(numbers % 7 == 0, np.nan, (numbers % 100_000) / 100)),
            lambda: pd.Series(np.datetime64("2026-01-01T00:00:00") + (numbers * 61).astype("timedelta64[s]")),
        )
        names = ("ID", "NAME", "AMOUNT", "UPDATED_AT")
        data = {}
        for index in range(self.columns):
            kind = index % len(makers)
            suffix = "" if index < len(makers) else f"_{index // len(makers) + 1}"
            data[names[kind] + suffix] = np.asarray(makers[kind]())
        return pd.DataFrame(data)

    def _act(self, name: str, argument: str) -> None:
        if name == "hold":
            megabytes = _MEGABYTES.match(argument)
            if megabytes:
                self._held.append(bytearray(int(megabytes.group(1)) * 1024 * 1024))
        elif name == "sleep":
            time.sleep(float(argument or 0))
        elif name == "memory_error":
            raise MemoryError("fake: memory_error")
        elif name == "exit":
            os._exit(int(argument or 1))
