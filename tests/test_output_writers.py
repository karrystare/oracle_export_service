"""The two Output writers a Worker uses: rows in memory -> workbook bytes / JSON bytes."""

import json
from datetime import datetime
from io import BytesIO

import openpyxl
import pandas as pd

from export_service.adapters.excel.template_writer import OpenpyxlExcelWriter
from export_service.adapters.json.writer import PandasJsonWriter
from export_service.ports.building import Placement


def sales_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ID": [1, 2],
            "NAME": ["Ana", None],
            "AMOUNT": [12.5, None],
            "SOLD_AT": [datetime(2026, 1, 31, 13, 45, 7, 123456), None],
        }
    )


def test_json_is_an_array_of_row_objects_with_iso_dates_numbers_and_nulls():
    rows = json.loads(PandasJsonWriter().write(sales_frame()))

    assert rows == [
        {"ID": 1, "NAME": "Ana", "AMOUNT": 12.5, "SOLD_AT": "2026-01-31T13:45:07.123456"},
        {"ID": 2, "NAME": None, "AMOUNT": None, "SOLD_AT": None},
    ]


def test_json_keeps_non_ascii_text_as_utf8():
    data = PandasJsonWriter().write(pd.DataFrame({"CITY": ["Hà Nội"]}))

    assert json.loads(data.decode("utf-8")) == [{"CITY": "Hà Nội"}]


def template_with_cover() -> bytes:
    workbook = openpyxl.Workbook()
    cover = workbook.active
    cover.title = "Cover"
    cover["A1"] = "Sales pack"
    data = workbook.create_sheet("Data")
    data["A1"] = "Monthly sales"
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_excel_values_go_on_the_target_sheet_from_the_start_cell_inside_the_template():
    progress = []

    build = OpenpyxlExcelWriter().write(
        template_with_cover(),
        sales_frame(),
        Placement(target_sheet="Data", start_cell="C5", write_headers=False, rows_per_sheet=1_000_000),
        progress=lambda done, total: progress.append((done, total)),
    )

    workbook = openpyxl.load_workbook(BytesIO(build.data))
    assert workbook.sheetnames == ["Cover", "Data"]
    assert workbook["Cover"]["A1"].value == "Sales pack"
    sheet = workbook["Data"]
    assert sheet["A1"].value == "Monthly sales"
    assert [[cell.value for cell in row] for row in sheet["C5:F6"]] == [
        [1, "Ana", 12.5, datetime(2026, 1, 31, 13, 45, 7, 123000)],
        [2, None, None, None],
    ]
    assert sheet["B5"].value is None and sheet["C4"].value is None and sheet["C7"].value is None
    assert build.sheets == 1
    assert progress[-1] == (2, 2)
