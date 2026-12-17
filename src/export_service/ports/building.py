"""Ports a Worker uses: fetch the rows, then build each Output from them, all in memory."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import pandas as pd

# Called with (rows written so far, total rows).
Progress = Callable[[int, int], None]


class DataSource(Protocol):
    method: str

    def fetch(self, sql: str, params: dict[str, str], row_limit: int | None = None) -> "pd.DataFrame":
        """Every row of the query, in memory. The connection is closed before this returns."""
        ...


@dataclass(frozen=True)
class Placement:
    target_sheet: str
    start_cell: str
    write_headers: bool
    rows_per_sheet: int


@dataclass(frozen=True)
class ExcelBuild:
    data: bytes
    sheets: int
    cleaning_counts: dict[str, int]


class ExcelWriter(Protocol):
    """Where the team's own library plugs in later: Template bytes + rows + placement -> workbook bytes."""

    def write(self, template: bytes, frame: "pd.DataFrame", placement: Placement, progress: Progress) -> ExcelBuild: ...


class JsonWriter(Protocol):
    def write(self, frame: "pd.DataFrame") -> bytes: ...
