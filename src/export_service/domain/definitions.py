"""Definitions: a named Oracle query plus how its Outputs are built (see GLOSSARY.md: Definition)."""

import re
from dataclasses import dataclass
from datetime import datetime

EXCEL_MAX_ROWS = 1_048_576
EXCEL_MAX_COLUMNS = 16_384
DEFAULT_ROWS_PER_SHEET = 1_000_000
# A Plain Workbook's rows go on this sheet, then on "Data (2)", "Data (3)"...
PLAIN_SHEET = "Data"

_BIND = re.compile(r"[A-Za-z][A-Za-z0-9_$#]*")
_Q_QUOTE_CLOSERS = {"[": "]", "{": "}", "(": ")", "<": ">"}


def sql_parameters(sql: str) -> list[str]:
    """The :name placeholders in the SQL, in order of first use, ignoring strings and comments.

    Oracle bind names are case-insensitive, so :p and :P are one Parameter.
    """
    found: dict[str, str] = {}
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if sql.startswith("--", i):
            end = sql.find("\n", i)
            i = n if end < 0 else end + 1
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            i = n if end < 0 else end + 2
        elif ch in "qQ" and i + 2 < n and sql[i + 1] == "'" and not _is_word_char(sql, i - 1):
            closer = _Q_QUOTE_CLOSERS.get(sql[i + 2], sql[i + 2])
            end = sql.find(closer + "'", i + 3)
            i = n if end < 0 else end + 2
        elif ch == "'":
            i = _skip_quoted(sql, i, "'")
        elif ch == '"':
            i = _skip_quoted(sql, i, '"')
        elif ch == ":":
            match = _BIND.match(sql, i + 1)
            if match:
                found.setdefault(match.group(0).lower(), match.group(0))
                i = match.end()
            else:
                i += 1
        else:
            i += 1
    return list(found.values())


def _skip_quoted(sql: str, start: int, quote: str) -> int:
    """The index just past a quoted string; a doubled quote inside it is an escaped quote."""
    i = start + 1
    while i < len(sql):
        if sql[i] == quote:
            if i + 1 < len(sql) and sql[i + 1] == quote:
                i += 2
                continue
            return i + 1
        i += 1
    return len(sql)


def _is_word_char(sql: str, index: int) -> bool:
    return index >= 0 and (sql[index].isalnum() or sql[index] in "_$#")


_CELL = re.compile(r"([A-Za-z]{1,3})([1-9][0-9]{0,6})")


@dataclass(frozen=True)
class Cell:
    """A cell reference like C5: column and row both count from 1."""

    column: int
    row: int

    @classmethod
    def parse(cls, reference: str) -> "Cell":
        """Raises ValueError with a message a person can act on."""
        match = _CELL.fullmatch(reference.strip())
        if not match:
            raise ValueError("Use a cell reference like C5.")
        column = 0
        for letter in match.group(1).upper():
            column = column * 26 + (ord(letter) - ord("A") + 1)
        row = int(match.group(2))
        if column > EXCEL_MAX_COLUMNS:
            raise ValueError("That cell is past Excel's last column (XFD).")
        if row > EXCEL_MAX_ROWS:
            raise ValueError(f"That cell is past Excel's last row ({EXCEL_MAX_ROWS:,}).")
        return cls(column, row)


def placement_errors(start_cell: str, write_headers: bool, rows_per_sheet: int) -> dict[str, str]:
    """What's wrong with where the data goes in the Template, by field."""
    errors: dict[str, str] = {}
    try:
        cell = Cell.parse(start_cell)
    except ValueError as error:
        errors["start_cell"] = str(error)
        cell = None
    if cell is not None and write_headers and cell.row == 1:
        errors["start_cell"] = "Headers go in the row above the Start Cell, so it must be row 2 or lower."
    if rows_per_sheet < 1:
        errors["rows_per_sheet"] = "Rows per sheet must be at least 1."
    elif cell is not None:
        most = EXCEL_MAX_ROWS - cell.row + 1
        if rows_per_sheet > most:
            errors["rows_per_sheet"] = (
                f"Starting at row {cell.row}, a sheet holds at most {most:,} rows (Excel's limit is {EXCEL_MAX_ROWS:,})."
            )
    return errors


@dataclass(frozen=True)
class TemplateFile:
    filename: str
    data: bytes


@dataclass(frozen=True)
class DefinitionDraft:
    """What an Admin typed into the editor. template=None means "keep the current one".

    use_template=False is a Plain Workbook: any Template is dropped and pandas writes the Excel Output.
    """

    name: str
    description: str
    connection_name: str
    sql_text: str
    output_xlsx: bool
    output_json: bool
    template: TemplateFile | None
    target_sheet: str | None
    start_cell: str
    write_headers: bool
    rows_per_sheet: int = DEFAULT_ROWS_PER_SHEET
    copy_template_from: int | None = None
    use_template: bool = True


@dataclass(frozen=True)
class Definition:
    id: int
    name: str
    description: str
    connection_name: str
    sql_text: str
    output_xlsx: bool
    output_json: bool
    template_filename: str | None
    template_sha256: str | None
    target_sheet: str | None
    start_cell: str
    write_headers: bool
    rows_per_sheet: int
    created_by: int | None
    created_at: datetime
    updated_by: int | None
    updated_at: datetime
    updated_by_name: str | None = None
    deleted_at: datetime | None = None

    @property
    def parameters(self) -> list[str]:
        return sql_parameters(self.sql_text)

    @property
    def outputs(self) -> list[str]:
        return [label for label, wanted in (("Excel", self.output_xlsx), ("JSON", self.output_json)) if wanted]

    @property
    def uses_template(self) -> bool:
        """With a Template its Excel Output fills it; without one, pandas writes a Plain Workbook."""
        return self.template_filename is not None


@dataclass(frozen=True)
class StoredDefinition:
    """A checked Definition as the store saves it; the Template's hash is worked out already."""

    name: str
    description: str
    connection_name: str
    sql_text: str
    output_xlsx: bool
    output_json: bool
    target_sheet: str | None
    start_cell: str
    write_headers: bool
    rows_per_sheet: int
