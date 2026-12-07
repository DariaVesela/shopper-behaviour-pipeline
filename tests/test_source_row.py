"""Tests for turning a row of the source CSV files into an Event."""

from pathlib import Path

import pytest

from schemas.event import IngestPath, InvalidEventError
from schemas.event_id import event_id
from schemas.source_row import SOURCE_COLUMNS, event_from_source_row, source_records


def source_row(**changes: str) -> dict[str, str]:
    """A row as csv.DictReader reads it from a source file: every value is text."""
    row = {
        "event_time": "2019-10-01 00:00:05 UTC",
        "event_type": "view",
        "product_id": "5802432",
        "category_id": "1487580009471148064",
        "category_code": "appliances.environment.vacuum",
        "brand": "runail",
        "price": "0.32",
        "user_id": "557746614",
        "user_session": "4cf9a8b0-7af7-4d6d-a2cf-40a7b9e1b1b3",
    }
    return row | changes


def test_a_source_row_becomes_a_typed_event_with_its_event_id() -> None:
    event = event_from_source_row(source_row(), "data/raw/2019-Oct.csv", 7, IngestPath.BACKFILL)

    assert event == {
        "event_id": event_id("2019-Oct.csv", 7),
        "ingest_path": "backfill",
        "event_time": "2019-10-01 00:00:05 UTC",
        "event_type": "view",
        "product_id": 5802432,
        "category_id": 1487580009471148064,
        "category_code": "appliances.environment.vacuum",
        "brand": "runail",
        "price": 0.32,
        "user_id": 557746614,
        "user_session": "4cf9a8b0-7af7-4d6d-a2cf-40a7b9e1b1b3",
    }


@pytest.mark.parametrize(
    "column", ["category_id", "category_code", "brand", "price", "user_session"]
)
def test_an_empty_optional_column_becomes_null(column: str) -> None:
    event = event_from_source_row(source_row(**{column: ""}), "2019-Oct.csv", 1, IngestPath.STREAM)

    assert event[column] is None


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("product_id", ""),
        ("user_id", ""),
        ("event_time", ""),
        ("product_id", "12a"),
        ("price", "cheap"),
        ("category_id", "1.5"),
        ("event_type", "click"),
        ("event_time", "2019-10-01T00:00:05Z"),
        ("event_time", "2019-10-01 0:00:05 UTC"),
    ],
)
def test_a_row_that_is_not_a_valid_event_is_rejected_naming_the_column(
    column: str, value: str
) -> None:
    with pytest.raises(InvalidEventError) as rejected:
        event_from_source_row(source_row(**{column: value}), "2019-Oct.csv", 1, IngestPath.STREAM)

    assert rejected.value.field == column


def test_a_row_with_too_few_fields_is_rejected_naming_the_first_missing_column() -> None:
    # csv.DictReader fills the columns a short row lacks with None.
    row = source_row(user_id=None, user_session=None)

    with pytest.raises(InvalidEventError) as rejected:
        event_from_source_row(row, "2019-Oct.csv", 1, IngestPath.STREAM)

    assert rejected.value.field == "user_id"


def test_a_row_with_too_many_fields_is_rejected() -> None:
    # csv.DictReader puts a long row's extra values in a list under the key None.
    row = source_row() | {None: ["surplus"]}

    with pytest.raises(InvalidEventError, match="more fields"):
        event_from_source_row(row, "2019-Oct.csv", 1, IngestPath.STREAM)


def test_source_records_are_numbered_as_csv_reader_yields_them_counting_blank_lines(
    tmp_path: Path,
) -> None:
    source = tmp_path / "2019-Oct.csv"
    header = ",".join(SOURCE_COLUMNS)
    first = "2019-10-01 00:00:01 UTC,view,1,,,,,7,"
    second = "2019-10-01 00:00:02 UTC,view,2,,,,,7,"
    source.write_text(f"{header}\n{first}\n\n{second}\n", encoding="utf-8")

    numbered = [(number, record.get("product_id")) for number, record in source_records(source)]

    # The blank line is record 2 (an empty record), so the second event is record 3.
    assert numbered == [(1, "1"), (2, None), (3, "2")]
