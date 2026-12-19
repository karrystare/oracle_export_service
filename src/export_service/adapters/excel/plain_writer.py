"""Excel Output without a Template: a Plain Workbook, written by pandas (`DataFrame.to_excel`).

This is the PlainExcelWriter port's implementation. pandas writes through openpyxl, into memory,
like the Template writer, so no other Excel library is needed.

- **One sheet, then Split Sheets.** The rows go on a sheet called "Data". After `rows_per_sheet`
  rows they continue on "Data (2)", "Data (3)" and so on.
- **Start Cell and headers** work as with a Template: the first value goes in the Start Cell, and
  with headers on, the column names go in the row above it, on every sheet.
- **pandas' own look.** No formatting except pandas' date format; there's no Style Row to copy.
- **Chunks.** The rows are written `chunk_rows` at a time, so progress is reported as it goes.
- **Cleaning and text** as in the Template writer: values Excel can't hold are cleaned and counted
  (on a copy of each chunk, so the JSON Output keeps the original values), and a value like "=1+1"
  or "#N/A" is written as text, never as a formula or an error.
"""

from collections import Counter
from io import BytesIO
from math import ceil

import pandas as pd
from openpyxl.worksheet.worksheet import Worksheet

from export_service.adapters.excel.cleaning import clean_value, split_sheet_title
from export_service.domain.definitions import Cell
from export_service.ports.building import ExcelBuild, Placement, Progress


class PandasExcelWriter:
    def __init__(self, chunk_rows: int = 10_000) -> None:
        self._chunk_rows = chunk_rows

    def write(self, frame: pd.DataFrame, placement: Placement, progress: Progress) -> ExcelBuild:
        start = Cell.parse(placement.start_cell)
        total, per_sheet = len(frame), placement.rows_per_sheet
        sheets = max(1, ceil(total / per_sheet))
        counts: Counter[str] = Counter()
        buffer = BytesIO()
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            for number in range(1, sheets + 1):
                at = {"sheet_name": split_sheet_title(placement.target_sheet, number),
                      "startcol": start.column - 1, "index": False}
                first = (number - 1) * per_sheet
                last = min(first + per_sheet, total)
                # pandas counts rows from 0: the Start Cell's row is start.row - 1.
                if placement.write_headers:
                    frame.iloc[0:0].to_excel(writer, startrow=start.row - 2, header=True, **at)
                elif first == last:
                    frame.iloc[0:0].to_excel(writer, startrow=start.row - 1, header=False, **at)  # the sheet itself
                for begin in range(first, last, self._chunk_rows):
                    end = min(begin + self._chunk_rows, last)
                    chunk = _cleaned(frame.iloc[begin:end], counts)
                    chunk.to_excel(writer, startrow=start.row - 1 + begin - first, header=False, **at)
                    progress(end, total)
                _keep_text(writer.book[at["sheet_name"]])
            if total == 0:
                progress(0, 0)
        return ExcelBuild(data=buffer.getvalue(), sheets=sheets, cleaning_counts=dict(counts))


def _cleaned(chunk: pd.DataFrame, counts: Counter) -> pd.DataFrame:
    """The chunk with every value Excel can hold; the columns that needed nothing are shared, not copied."""
    replaced: dict[int, pd.Series] = {}
    for position, dtype in enumerate(chunk.dtypes):
        column = chunk.iloc[:, position]
        if isinstance(dtype, pd.DatetimeTZDtype):
            counts["timezone"] += int(column.notna().sum())
            replaced[position] = column.dt.tz_convert("UTC").dt.tz_localize(None)
        elif dtype == object or isinstance(dtype, pd.StringDtype):
            replaced[position] = column.map(lambda value: clean_value(value, counts)).astype(object)
    if not replaced:
        return chunk
    chunk = chunk.copy(deep=False)
    for position, column in replaced.items():
        chunk.isetitem(position, column)
    return chunk


def _keep_text(sheet: Worksheet) -> None:
    # openpyxl reads text starting with "=" as a formula and "#N/A" and the like as errors.
    for cell in sheet._cells.values():
        if cell.data_type == "f" or cell.data_type == "e":
            cell.data_type = "s"
