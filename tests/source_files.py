"""Small source CSV files for tests, in the dataset's column layout."""

import csv
from pathlib import Path

from schemas.source_row import SOURCE_COLUMNS


def row(time: str, event_type: str = "view", **changes: str) -> list[str]:
    """A source row at `time` (HH:MM:SS on 2019-10-01); `changes` overrides other columns."""
    values = {
        "event_time": f"2019-10-01 {time} UTC",
        "event_type": event_type,
        "product_id": "100",
        "category_id": "1487580005134238553",
        "category_code": "",
        "brand": "runail",
        "price": "5.00",
        "user_id": "1",
        "user_session": "s1",
    } | changes
    return [values[column] for column in SOURCE_COLUMNS]


def write_source(folder: Path, name: str, rows: list[list[str]]) -> Path:
    """Write `rows` under a header row to `folder`/`name`, as the source files are laid out."""
    path = folder / name
    with path.open("w", newline="", encoding="utf-8") as source:
        writer = csv.writer(source)
        writer.writerow(SOURCE_COLUMNS)
        writer.writerows(rows)
    return path
