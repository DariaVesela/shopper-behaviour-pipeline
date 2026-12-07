"""Tests for the replayer's event reader."""

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from replayer.reader import EventReader, UnsortedSourceError
from schemas.event_id import event_id
from tests.source_files import row, write_source


def test_events_come_out_in_event_time_order_across_files_with_ties_by_file_then_line(
    tmp_path: Path,
) -> None:
    # Passed in the "wrong" order: ties still go to the file whose name sorts first.
    november = write_source(
        tmp_path,
        "2019-Nov.csv",
        [row("00:00:02", product_id="21"), row("00:00:04", product_id="22")],
    )
    october = write_source(
        tmp_path,
        "2019-Oct.csv",
        [
            row("00:00:01", product_id="11"),
            row("00:00:02", product_id="12"),
            row("00:00:02", product_id="13"),
            row("00:00:03", product_id="14"),
        ],
    )

    events = list(EventReader([november, october]))

    # "2019-Nov.csv" sorts before "2019-Oct.csv", so its 00:00:02 event comes first.
    assert [event["product_id"] for event in events] == [11, 21, 12, 13, 14, 22]


def test_event_ids_come_from_the_file_name_and_record_number_after_the_header(
    tmp_path: Path,
) -> None:
    source = write_source(tmp_path, "2019-Oct.csv", [row("00:00:01"), row("00:00:02")])

    events = list(EventReader([source]))

    assert [event["event_id"] for event in events] == [
        event_id("2019-Oct.csv", 1),
        event_id("2019-Oct.csv", 2),
    ]
    assert {event["ingest_path"] for event in events} == {"stream"}


def test_invalid_rows_are_counted_logged_and_skipped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    source = write_source(
        tmp_path,
        "2019-Oct.csv",
        [row("00:00:01"), row("00:00:02", "click"), row("00:00:03", product_id="")],
    )
    reader = EventReader([source])

    events = list(reader)

    assert [event["event_id"] for event in events] == [event_id("2019-Oct.csv", 1)]
    assert reader.invalid_record_count == 2
    assert "2019-Oct.csv record 2" in caplog.text
    assert "2019-Oct.csv record 3" in caplog.text


def on(day: int, time: str, event_type: str = "view") -> list[str]:
    """A source row at `time` on 2019-10-`day`."""
    return row(time, event_type, event_time=f"2019-10-{day:02d} {time} UTC")


def test_a_one_day_range_returns_only_that_days_events(tmp_path: Path) -> None:
    source = write_source(
        tmp_path,
        "2019-Oct.csv",
        [on(1, "23:59:59"), on(2, "00:00:00"), on(2, "23:59:59"), on(3, "00:00:00")],
    )

    events = list(EventReader([source], start=datetime(2019, 10, 2), end=datetime(2019, 10, 3)))

    assert [event["event_time"] for event in events] == [
        "2019-10-02 00:00:00 UTC",
        "2019-10-02 23:59:59 UTC",
    ]


def test_a_file_is_not_read_past_the_end_of_the_range(tmp_path: Path) -> None:
    source = write_source(
        tmp_path, "2019-Oct.csv", [on(1, "12:00:00"), on(2, "12:00:00"), on(3, "12:00:00", "click")]
    )
    reader = EventReader([source], end=datetime(2019, 10, 2))

    events = list(reader)

    assert len(events) == 1
    # The invalid row after the range is never read.
    assert reader.invalid_record_count == 0


def test_a_file_out_of_event_time_order_stops_the_read_naming_the_record(tmp_path: Path) -> None:
    source = write_source(
        tmp_path, "2019-Oct.csv", [row("00:00:01"), row("00:00:03"), row("00:00:02")]
    )

    with pytest.raises(UnsortedSourceError, match=r"2019-Oct\.csv record 3"):
        list(EventReader([source]))


def test_rows_before_the_start_of_the_range_are_skipped_without_being_checked(
    tmp_path: Path,
) -> None:
    source = write_source(tmp_path, "2019-Oct.csv", [on(1, "12:00:00", "click"), on(2, "12:00:00")])
    reader = EventReader([source], start=datetime(2019, 10, 2))

    events = list(reader)

    assert len(events) == 1
    assert reader.invalid_record_count == 0


def test_event_ids_keep_counting_records_past_blank_and_invalid_ones(tmp_path: Path) -> None:
    october = write_source(tmp_path, "2019-Oct.csv", [row("00:00:01"), row("00:00:02", "click")])
    with october.open("a", encoding="utf-8") as source:
        source.write("\n")  # a blank line: record 3
    with october.open("a", newline="", encoding="utf-8") as source:
        csv.writer(source).writerow(row("00:00:03"))  # record 4
    november = write_source(tmp_path, "2019-Nov.csv", [row("00:00:04")])
    reader = EventReader([october, november])

    events = list(reader)

    assert [event["event_id"] for event in events] == [
        event_id("2019-Oct.csv", 1),
        event_id("2019-Oct.csv", 4),
        event_id("2019-Nov.csv", 1),
    ]
    assert reader.invalid_record_count == 2


def test_a_range_given_in_another_time_zone_is_converted_to_utc(tmp_path: Path) -> None:
    source = write_source(tmp_path, "2019-Oct.csv", [on(1, "22:59:59"), on(1, "23:00:00")])
    # Midnight on 2 October in UTC+1 is 23:00 on 1 October in UTC.
    utc_plus_one = timezone(timedelta(hours=1))

    events = list(EventReader([source], start=datetime(2019, 10, 2, tzinfo=utc_plus_one)))

    assert [event["event_time"] for event in events] == ["2019-10-01 23:00:00 UTC"]


def test_reading_again_counts_invalid_records_afresh(tmp_path: Path) -> None:
    source = write_source(tmp_path, "2019-Oct.csv", [row("00:00:01", "click")])
    reader = EventReader([source])

    list(reader)
    list(reader)

    assert reader.invalid_record_count == 1
