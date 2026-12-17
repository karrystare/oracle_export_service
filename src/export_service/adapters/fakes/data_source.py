"""A DataSource that makes up rows, for demo mode and tests: no Oracle needed.

The columns cycle through number, text, amount (with nulls) and timestamp, so memory behaves
roughly like a real table of that shape.
"""

import numpy as np
import pandas as pd


class FakeDataSource:
    method = "fake"

    def __init__(self, rows: int, columns: int) -> None:
        self.rows = rows
        self.columns = columns

    def fetch(self, sql: str, params: dict[str, str], row_limit: int | None = None) -> pd.DataFrame:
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
