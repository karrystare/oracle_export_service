"""What both Excel writers do to values Excel can't hold, and how they name Split Sheets."""

from collections import Counter
from datetime import UTC, datetime

import pandas as pd
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

EXCEL_MAX_TEXT = 32_767
SHEET_NAME_MAX = 31


def clean_value(value, counts: Counter):
    """The value as Excel can hold it, counting each change by kind. Empty values become None.

    Timezone-aware datetimes become UTC without the timezone, illegal XML control characters are
    removed, and text is cut to 32,767 characters.
    """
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


def split_sheet_title(title: str, number: int) -> str:
    """Sheet `number` of an Output: the first keeps `title`, later ones are "Data (2)", "Data (3)"..."""
    if number == 1:
        return title
    suffix = f" ({number})"
    return title[: SHEET_NAME_MAX - len(suffix)] + suffix
