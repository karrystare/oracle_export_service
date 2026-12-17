"""Excel Outputs look like their Template: Style Row copied down, headers, Split Sheets, cleaned values."""

from datetime import UTC, datetime, timedelta, timezone
from io import BytesIO

import openpyxl
import pandas as pd
import pytest
from openpyxl.styles import Border, Font, PatternFill, Side
from openpyxl.styles.numbers import is_date_format

from export_service.adapters.excel.template_writer import OpenpyxlExcelWriter
from export_service.ports.building import Placement

YELLOW = "FFFFFF00"
RED = "FFFF0000"


def styled_template() -> bytes:
    """Cover, Data, Notes. Data has a merged title, a header row (4), a Style Row (5) and a sample row (6)."""
    workbook = openpyxl.Workbook()
    workbook.active.title = "Cover"
    workbook["Cover"]["A1"] = "Sales pack"
    sheet = workbook.create_sheet("Data")
    sheet["A1"] = "Monthly sales"
    sheet.merge_cells("A1:D1")
    sheet["C4"].font = Font(bold=True, color="FF0000FF")  # header row style, kept as it is
    sheet["C5"].font = Font(bold=True)
    sheet["C5"].fill = PatternFill("solid", start_color=YELLOW)
    sheet["D5"].number_format = "#,##0.00"
    sheet["D5"].border = Border(bottom=Side(style="thin"))
    sheet["E5"].font = Font(italic=True)  # General number format: dates need one added
    sheet["F5"].fill = PatternFill("solid", start_color=RED)
    sheet["C6"] = "sample"
    workbook.create_sheet("Notes")["A1"] = "Read me"
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def rows(count: int) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ID": list(range(1, count + 1)),
            "AMOUNT": [n * 1.5 for n in range(1, count + 1)],
            "SOLD_AT": [datetime(2026, 1, n) for n in range(1, count + 1)],
            "NOTE": [None] * count,  # the last column is empty: its cells still take F5's style
        }
    )


def build(frame, start_cell="C5", write_headers=False, rows_per_sheet=1_000_000, template=None, target="Data"):
    progress = []
    result = OpenpyxlExcelWriter().write(
        template or styled_template(),
        frame,
        Placement(target, start_cell, write_headers, rows_per_sheet),
        progress=lambda done, total: progress.append((done, total)),
    )
    return result, openpyxl.load_workbook(BytesIO(result.data)), progress


def assert_style_row_copied(sheet, data_rows):
    for row in data_rows:
        assert sheet[f"C{row}"].font.bold and sheet[f"C{row}"].fill.start_color.rgb == YELLOW, row
        assert sheet[f"D{row}"].number_format == "#,##0.00" and sheet[f"D{row}"].border.bottom.style == "thin", row
        assert sheet[f"E{row}"].font.italic and is_date_format(sheet[f"E{row}"].number_format), row
        assert sheet[f"F{row}"].value is None and sheet[f"F{row}"].fill.start_color.rgb == RED, row


def test_every_data_row_takes_the_style_row_formatting_even_its_empty_cells():
    _, workbook, _ = build(rows(4))

    sheet = workbook["Data"]
    assert [[cell.value for cell in row] for row in sheet["C5:F8"]] == [
        [n, n * 1.5, datetime(2026, 1, n), None] for n in range(1, 5)
    ]
    assert_style_row_copied(sheet, range(5, 9))
    assert sheet["C9"].value is None and not sheet["C9"].font.bold


def test_headers_go_in_the_row_above_the_start_cell_and_data_still_starts_there():
    _, workbook, _ = build(rows(2), write_headers=True)

    sheet = workbook["Data"]
    assert [cell.value for cell in sheet[4][2:6]] == ["ID", "AMOUNT", "SOLD_AT", "NOTE"]
    assert sheet["C4"].font.color.rgb == "FF0000FF", "the header row keeps the Template's own style"
    assert sheet["C5"].value == 1


def test_without_headers_the_row_above_is_left_alone():
    _, workbook, _ = build(rows(2))

    assert [cell.value for cell in workbook["Data"][4][2:6]] == [None, None, None, None]


def test_long_exports_continue_on_split_sheets_copied_from_the_untouched_template():
    result, workbook, progress = build(rows(7), write_headers=True, rows_per_sheet=3)

    assert workbook.sheetnames == ["Cover", "Data", "Data (2)", "Data (3)", "Notes"]
    assert result.sheets == 3
    first, second, third = workbook["Data"], workbook["Data (2)"], workbook["Data (3)"]
    assert [row[0].value for row in first["C5:C7"]] == [1, 2, 3]
    assert [row[0].value for row in second["C5:C7"]] == [4, 5, 6]
    assert third["C5"].value == 7
    # Copied from the Template as it was, not from the filled-in first sheet:
    assert third["C6"].value == "sample" and third["C7"].value is None
    for sheet, data_rows in ((first, range(5, 8)), (second, range(5, 8)), (third, range(5, 6))):
        assert sheet["A1"].value == "Monthly sales" and "A1:D1" in sheet.merged_cells
        assert [cell.value for cell in sheet[4][2:6]] == ["ID", "AMOUNT", "SOLD_AT", "NOTE"]
        assert_style_row_copied(sheet, data_rows)
    assert progress[-1] == (7, 7)


def test_split_sheet_names_stay_within_excels_31_characters():
    long_name = "Quarterly regional sales detail"  # 31 characters
    workbook = openpyxl.Workbook()
    workbook.active.title = long_name
    buffer = BytesIO()
    workbook.save(buffer)

    _, result, _ = build(rows(3), start_cell="A2", rows_per_sheet=2, template=buffer.getvalue(), target=long_name)

    assert result.sheetnames == [long_name, "Quarterly regional sales de (2)"]


def test_values_excel_cannot_hold_are_cleaned_counted_and_left_alone_for_json():
    frame = pd.DataFrame(
        {
            "SOLD_AT": pd.Series([datetime(2026, 1, 5, 9, 30, tzinfo=timezone(timedelta(hours=7))), None]),
            "TEXT": ["bell\x07 and null\x00 inside", "x" * 40_000],
            "PLAIN": ["fine", "also fine"],
        }
    )
    original = frame.copy()

    result, workbook, _ = build(frame, start_cell="A2", template=styled_template())

    sheet = workbook["Data"]
    assert sheet["A2"].value == datetime(2026, 1, 5, 2, 30)  # converted to UTC, timezone dropped
    assert sheet["B2"].value == "bell and null inside"
    assert sheet["B3"].value == "x" * 32_767
    assert result.cleaning_counts == {"timezone": 1, "illegal_characters": 1, "long_text": 1}
    pd.testing.assert_frame_equal(frame, original)


def test_text_that_looks_like_a_formula_is_written_as_text():
    _, workbook, _ = build(pd.DataFrame({"NOTE": ["=HYPERLINK(\"http://x\")", "=1+1"]}), start_cell="A2")

    sheet = workbook["Data"]
    assert (sheet["A2"].value, sheet["A2"].data_type) == ('=HYPERLINK("http://x")', "s")
    assert (sheet["A3"].value, sheet["A3"].data_type) == ("=1+1", "s")


def test_an_export_with_no_rows_still_writes_the_headers():
    result, workbook, progress = build(rows(0), write_headers=True)

    assert [cell.value for cell in workbook["Data"][4][2:6]] == ["ID", "AMOUNT", "SOLD_AT", "NOTE"]
    assert result.sheets == 1
    assert progress[-1] == (0, 0)
