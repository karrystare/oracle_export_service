"""JSON Output: an array of row objects, built in memory by pandas."""

import pandas as pd


class PandasJsonWriter:
    def write(self, frame: pd.DataFrame) -> bytes:
        # ISO-8601 with microseconds, so Oracle TIMESTAMP values keep their precision.
        # Numbers stay numbers; NULL, NaN and NaT become null.
        text = frame.to_json(orient="records", date_format="iso", date_unit="us", force_ascii=False)
        return text.encode("utf-8")
