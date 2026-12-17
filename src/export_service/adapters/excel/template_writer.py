"""Excel Output: the Template loaded in normal mode, with the rows written in from the Start Cell.

This is the ExcelWriter port's openpyxl implementation, and where the team's own library plugs in later.

- **Style Row.** Data column i takes the style of the Template cell at (Start Cell row, Start Cell
  column + i), on every data row, empty cells included. The cells share that cell's style
  (openpyxl's `cell._style`) instead of each holding a copy, which keeps big exports smaller in memory.
  A date in a column whose Style Row cell has no date format gets the style plus a date format.
- **Headers.** With headers on, the column names go in the row above the Start Cell; that row keeps
  the Template's styles.
- **Written over, not inserted.** Template rows below the Start Cell are replaced by data rows;
  nothing is pushed down.
- **Split Sheets.** After `rows_per_sheet` rows, the rows continue on a copy of the Target Sheet made
  before anything was written, named "Data (2)", "Data (3)" and so on, placed after it. openpyxl copies
  values, styles and merged cells, but not images or charts.
- **Cleaning.** Values Excel can't hold are cleaned and counted: timezone-aware datetimes become UTC
  without the timezone, illegal XML control characters are removed, and text is cut to 32,767
  characters. The DataFrame itself is left alone, so the JSON Output keeps the original values.
- **Text stays text.** A value like "=1+1" or "#N/A" is written as text, never as a formula or error.
"""

from collections import Counter
from copy import copy
from datetime import UTC, datetime
from io import BytesIO
from math import ceil

import openpyxl
import pandas as pd
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.cell.cell import Cell as SheetCell
from openpyxl.styles.cell_style import StyleArray
from openpyxl.styles.numbers import is_date_format
from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.copier import WorksheetCopy
from openpyxl.worksheet.worksheet import Worksheet

from export_service.domain.definitions import Cell
from export_service.ports.building import ExcelBuild, Placement, Progress

EXCEL_MAX_TEXT = 32_767
SHEET_NAME_MAX = 31


class OpenpyxlExcelWriter:
    def __init__(self, progress_every: int = 1000) -> None:
        self._progress_every = progress_every

    def write(self, template: bytes, frame: pd.DataFrame, placement: Placement, progress: Progress) -> ExcelBuild:
        # Normal mode, not write-only: the Template's sheets, values and styles are kept.
        workbook = openpyxl.load_workbook(BytesIO(template))
        target = workbook[placement.target_sheet]
        start = Cell.parse(placement.start_cell)
        total = len(frame)
        per_sheet = placement.rows_per_sheet
        # Every Split Sheet is copied first, while the Target Sheet is still untouched.
        sheets = [target] + [
            _split_sheet(workbook, target, number) for number in range(2, max(1, ceil(total / per_sheet)) + 1)
        ]
        styles = _StyleRow(target, start, len(frame.columns))

        if placement.write_headers:
            for sheet in sheets:
                for offset, name in enumerate(frame.columns):
                    sheet.cell(row=start.row - 1, column=start.column + offset).value = str(name)

        counts: Counter[str] = Counter()
        sheet_number, sheet = 0, sheets[0]
        cells = sheet._cells
        row, on_sheet = start.row, 0
        for done, values in enumerate(frame.itertuples(index=False, name=None), start=1):
            if on_sheet == per_sheet:
                sheet_number += 1
                sheet = sheets[sheet_number]
                cells = sheet._cells
                row, on_sheet = start.row, 0
            for offset, value in enumerate(values):
                column = start.column + offset
                cell = SheetCell(sheet, row=row, column=column, value=_clean(value, counts))
                kind = cell.data_type
                if kind == "d":
                    cell._style = styles.for_date(offset, cell._style)
                else:
                    cell._style = styles.shared[offset]
                    if kind == "f" or kind == "e":
                        cell.data_type = "s"
                cells[(row, column)] = cell
            row += 1
            on_sheet += 1
            if done % self._progress_every == 0:
                progress(done, total)
        progress(total, total)

        buffer = BytesIO()
        workbook.save(buffer)
        return ExcelBuild(data=buffer.getvalue(), sheets=len(sheets), cleaning_counts=dict(counts))


class _StyleRow:
    """The Style Row's style per data column, plus date-formatted variants made as dates turn up."""

    def __init__(self, sheet: Worksheet, start: Cell, columns: int) -> None:
        self.shared: list[StyleArray] = []
        self._has_date_format: list[bool] = []
        for offset in range(columns):
            template_cell = sheet._cells.get((start.row, start.column + offset))
            style = template_cell._style if template_cell is not None else StyleArray()
            self.shared.append(style)
            self._has_date_format.append(template_cell is not None and is_date_format(template_cell.number_format))
        self._dated: dict[tuple[int, int], StyleArray] = {}

    def for_date(self, offset: int, bound: StyleArray) -> StyleArray:
        """`bound` is the cell's own style, which openpyxl gave a date format when the value was set."""
        if self._has_date_format[offset]:
            return self.shared[offset]
        key = (offset, bound.numFmtId)
        variant = self._dated.get(key)
        if variant is None:
            variant = copy(self.shared[offset])
            variant.numFmtId = bound.numFmtId
            self._dated[key] = variant
        return variant


def _clean(value, counts: Counter):
    if isinstance(value, str):
        if ILLEGAL_CHARACTERS_RE.search(value):
            value = ILLEGAL_CHARACTERS_RE.sub("", value)
            counts["illegal_characters"] += 1
        if len(value) > EXCEL_MAX_TEXT:
            value = value[:EXCEL_MAX_TEXT]
            counts["long_text"] += 1
        return value
    if isinstance(value, float):
        return None if value != value else value  # NaN is the only float not equal to itself
    if value is None or value is pd.NaT or value is pd.NA:
        return None
    if isinstance(value, datetime) and value.tzinfo is not None:
        counts["timezone"] += 1
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _split_sheet(workbook: Workbook, target: Worksheet, number: int) -> Worksheet:
    """What Workbook.copy_worksheet does, but under the final name and right after the previous sheet."""
    suffix = f" ({number})"
    title = target.title[: SHEET_NAME_MAX - len(suffix)] + suffix
    sheet = workbook.create_sheet(title=title, index=workbook.index(target) + number - 1)
    WorksheetCopy(source_worksheet=target, target_worksheet=sheet).copy_worksheet()
    return sheet
