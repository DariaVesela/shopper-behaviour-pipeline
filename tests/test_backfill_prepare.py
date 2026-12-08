"""Tests for preparing the backfill: one Avro file of events per source CSV."""

from pathlib import Path

import fastavro
import pytest

from backfill.prepare import InvalidSourceRecordError, prepare_backfill_file
from replayer.reader import EventReader
from schemas.event_id import event_id
from tests.source_files import row, write_source


def read_avro(path: Path) -> list[dict]:
    with path.open("rb") as avro_file:
        return list(fastavro.reader(avro_file))


def test_the_avro_file_holds_the_replayers_events_marked_as_backfill(tmp_path: Path) -> None:
    source = write_source(
        tmp_path,
        "2019-Oct.csv",
        [row("00:00:01"), row("00:00:02", "cart", brand=""), row("00:00:03", "purchase")],
    )

    prepared = prepare_backfill_file(source, tmp_path / "out")

    replayed = [event | {"ingest_path": "backfill"} for event in EventReader([source])]
    assert read_avro(prepared.path) == replayed
    assert prepared.path == tmp_path / "out" / "2019-Oct.avro"
    assert prepared.record_count == 3
    assert replayed[0]["event_id"] == event_id("2019-Oct.csv", 1)


def test_an_invalid_record_stops_the_prepare_and_leaves_no_file(tmp_path: Path) -> None:
    source = write_source(tmp_path, "2019-Oct.csv", [row("00:00:01"), row("00:00:02", "click")])
    out_dir = tmp_path / "out"

    with pytest.raises(InvalidSourceRecordError, match=r"2019-Oct\.csv record 2"):
        prepare_backfill_file(source, out_dir)

    assert list(out_dir.iterdir()) == []
