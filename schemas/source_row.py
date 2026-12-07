"""Turning a row of the source CSV files into an Event.

The replayer, the backfill and the data profile all read the source files through this, so an
event comes out the same whichever path reads it.
"""

import csv
import os
import re
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from schemas.event import EVENT_TIME_FORMAT, IngestPath, InvalidEventError, validate_event
from schemas.event_id import event_id

# The shape of EVENT_TIME_FORMAT; strptime alone would also accept e.g. a one-digit hour.
_EVENT_TIME_SHAPE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC")


def _event_time(text: str) -> str:
    """Return `text` if it is an event time in EVENT_TIME_FORMAT; raise ValueError otherwise."""
    if not _EVENT_TIME_SHAPE.fullmatch(text):
        raise ValueError(f"not in the form YYYY-MM-DD HH:MM:SS UTC: {text!r}")
    datetime.strptime(text, EVENT_TIME_FORMAT)  # rejects impossible dates such as month 13
    return text


# How each source column's text becomes its event field value. Every value is text in the CSV.
_COLUMN_TYPES: dict[str, Callable[[str], Any]] = {
    "event_time": _event_time,
    "event_type": str,
    "product_id": int,
    "category_id": int,
    "category_code": str,
    "brand": str,
    "price": float,
    "user_id": int,
    "user_session": str,
}

# The source files' columns, in file order.
SOURCE_COLUMNS = tuple(_COLUMN_TYPES)


def source_records(path: Path) -> Iterator[tuple[int, dict[str | None, Any]]]:
    """Each CSV record of a source file after its header, with its record number.

    Records are numbered from 1 as csv.reader yields them, which is what the event ID recipe
    counts: a blank line is an empty record and still takes a number (csv.DictReader would skip
    it and shift every later ID). Each record is a dict shaped as csv.DictReader makes one: a
    column the record lacks is None, and extra values are listed under the key None.
    """
    with path.open(newline="", encoding="utf-8") as source:
        records = csv.reader(source)
        header = next(records, None)
        if header is None:
            return
        for record_number, values in enumerate(records, start=1):
            record: dict[str | None, Any] = dict(zip(header, values, strict=False))
            record.update(dict.fromkeys(header[len(values) :]))
            if len(values) > len(header):
                record[None] = values[len(header) :]
            yield record_number, record


def event_from_source_row(
    row: Mapping[str, str],
    source_file: str | os.PathLike[str],
    record_number: int,
    ingest_path: IngestPath,
) -> dict[str, Any]:
    """Return the Event for CSV record `record_number` (1-based, no header) of `source_file`.

    `row` is a record as csv.DictReader reads it. An empty value is null. Raises
    InvalidEventError naming the first bad column if the row is not a valid event.
    """
    if None in row:
        raise InvalidEventError(None, "the row has more fields than the header")
    event: dict[str, Any] = {
        "event_id": event_id(source_file, record_number),
        "ingest_path": str(ingest_path),
    }
    for column, to_value in _COLUMN_TYPES.items():
        event[column] = _field_value(row, column, to_value)
    validate_event(event)
    return event


def _field_value(row: Mapping[str, str], column: str, to_value: Callable[[str], Any]) -> Any:
    text = row.get(column)
    if text is None:
        raise InvalidEventError(column, f"the row has no value for {column!r}")
    if text == "":
        return None
    try:
        return to_value(text)
    except ValueError as error:
        raise InvalidEventError(column, f"field {column!r} has invalid value {text!r}") from error
