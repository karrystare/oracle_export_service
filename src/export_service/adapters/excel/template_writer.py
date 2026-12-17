"""Excel Output: the Template loaded in normal mode, with the rows written in from the Start Cell.

This is the ExcelWriter port's openpyxl implementation, and where the team's own library plugs in later.
"""

from io import BytesIO

import openpyxl
import pandas as pd

from export_service.domain.definitions import Cell
from export_service.ports.building import ExcelBuild, Placement, Progress


class OpenpyxlExcelWriter:
    def __init__(self, progress_every: int = 1000) -> None:
        self._progress_every = progress_every

    def write(self, template: bytes, frame: pd.DataFrame, placement: Placement, progress: Progress) -> ExcelBuild:
        # Normal mode, not write-only: the Template's sheets, values and styles are kept.
        workbook = openpyxl.load_workbook(BytesIO(template))
        sheet = workbook[placement.target_sheet]
        start = Cell.parse(placement.start_cell)
        total = len(frame)
        row_number = start.row
        for done, values in enumerate(frame.itertuples(index=False, name=None), start=1):
            for offset, value in enumerate(values):
                # NaN and NaT are the only values not equal to themselves: they are empty cells.
                sheet.cell(row=row_number, column=start.column + offset, value=None if value != value else value)
            row_number += 1
            if done % self._progress_every == 0:
                progress(done, total)
        progress(total, total)
        buffer = BytesIO()
        workbook.save(buffer)
        return ExcelBuild(data=buffer.getvalue(), sheets=1, cleaning_counts={})
