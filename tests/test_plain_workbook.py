"""A Plain Workbook: an Excel Output with no Template, written by pandas (DataFrame.to_excel)."""

from datetime import datetime, timedelta, timezone
from io import BytesIO

import openpyxl
import pandas as pd

from export_service.adapters.excel.plain_writer import PandasExcelWriter
from export_service.ports.building import Placement


def rows(count: int) -> pd.DataFrame:
    return pd.DataFrame({
        "ID": list(range(1, count + 1)),
        "NAME": [f"row {n}" if n % 2 else None for n in range(1, count + 1)],
        "SOLD_AT": [datetime(2026, 1, n % 28 + 1) for n in range(1, count + 1)],
    })


def build(frame, start_cell="A2", write_headers=True, rows_per_sheet=1_000_000, chunk_rows=10_000):
    progress = []
    result = PandasExcelWriter(chunk_rows=chunk_rows).write(
        frame, Placement("Data", start_cell, write_headers, rows_per_sheet), lambda done, total: progress.append((done, total))
    )
    return result, openpyxl.load_workbook(BytesIO(result.data)), progress


def values(sheet, cells):
    return [[cell.value for cell in row] for row in sheet[cells]]


def test_the_rows_go_on_a_sheet_called_data_from_the_start_cell_with_headers_above():
    result, workbook, progress = build(rows(3), start_cell="C5")

    assert workbook.sheetnames == ["Data"] and result.sheets == 1
    sheet = workbook["Data"]
    assert values(sheet, "C4:E7") == [
        ["ID", "NAME", "SOLD_AT"],
        [1, "row 1", datetime(2026, 1, 2)],
        [2, None, datetime(2026, 1, 3)],  # an empty value is an empty cell
        [3, "row 3", datetime(2026, 1, 4)],
    ]
    assert sheet.max_row == 7 and sheet["B5"].value is None, "nothing outside the placement"
    assert progress[-1] == (3, 3)


def test_without_headers_the_rows_start_at_the_start_cell_and_nothing_goes_above():
    _, workbook, _ = build(rows(2), start_cell="B2", write_headers=False)

    sheet = workbook["Data"]
    assert values(sheet, "B1:D3") == [[None, None, None], [1, "row 1", datetime(2026, 1, 2)],
                                      [2, None, datetime(2026, 1, 3)]]


def test_long_exports_continue_on_split_sheets_each_with_its_own_headers():
    result, workbook, progress = build(rows(7), rows_per_sheet=3, chunk_rows=2)

    assert workbook.sheetnames == ["Data", "Data (2)", "Data (3)"] and result.sheets == 3
    assert [values(workbook[name], "A1:A4") for name in workbook.sheetnames] == [
        [["ID"], [1], [2], [3]],
        [["ID"], [4], [5], [6]],
        [["ID"], [7], [None], [None]],
    ]
    # Reported as each chunk is written, not only at the end:
    assert progress == [(2, 7), (3, 7), (5, 7), (6, 7), (7, 7)]


def test_values_excel_cannot_hold_are_cleaned_counted_and_left_alone_for_json():
    frame = pd.DataFrame({
        "SOLD_AT": pd.Series([datetime(2026, 1, 5, 9, 30, tzinfo=timezone(timedelta(hours=7))), None]),
        "TEXT": ["bell\x07 and null\x00 inside", "x" * 40_000],
        "MIXED": pd.Series([datetime(2026, 2, 1, 12, tzinfo=timezone(timedelta(hours=-5))), "plain"], dtype=object),
    })
    original = frame.copy()

    result, workbook, _ = build(frame, write_headers=False, start_cell="A1")

    sheet = workbook["Data"]
    assert sheet["A1"].value == datetime(2026, 1, 5, 2, 30)  # converted to UTC, timezone dropped
    assert sheet["B1"].value == "bell and null inside"
    assert sheet["B2"].value == "x" * 32_767
    assert sheet["C1"].value == datetime(2026, 2, 1, 17, 0) and sheet["C2"].value == "plain"
    assert result.cleaning_counts == {"timezone": 2, "illegal_characters": 1, "long_text": 1}
    pd.testing.assert_frame_equal(frame, original)


def test_text_that_looks_like_a_formula_or_an_error_is_written_as_text():
    _, workbook, _ = build(pd.DataFrame({"NOTE": ['=HYPERLINK("http://x")', "#N/A"]}), write_headers=False,
                           start_cell="A1")

    sheet = workbook["Data"]
    assert (sheet["A1"].value, sheet["A1"].data_type) == ('=HYPERLINK("http://x")', "s")
    assert (sheet["A2"].value, sheet["A2"].data_type) == ("#N/A", "s")


def test_an_export_with_no_rows_still_writes_the_headers():
    result, workbook, progress = build(rows(0), start_cell="B3")

    assert values(workbook["Data"], "B2:D2") == [["ID", "NAME", "SOLD_AT"]]
    assert result.sheets == 1
    assert progress[-1] == (0, 0)


def test_an_export_with_no_rows_and_no_headers_is_an_empty_data_sheet():
    result, workbook, _ = build(rows(0), write_headers=False)

    assert workbook.sheetnames == ["Data"] and result.sheets == 1
