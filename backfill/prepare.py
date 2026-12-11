"""Prepare the backfill: convert each source CSV into an Avro file of events.

Run with `make backfill-prepare`, which then makes the bucket's backfill/ match data/backfill/.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import fastavro

from schemas.event import IngestPath, InvalidEventError, load_event_schema
from schemas.source_row import event_from_source_row, source_records

REPO_ROOT = Path(__file__).resolve().parents[1]
RAW_DATA_DIR = REPO_ROOT / "data" / "raw"
BACKFILL_DIR = REPO_ROOT / "data" / "backfill"


class InvalidSourceRecordError(ValueError):
    """A source record that is not a valid event. The backfill is the whole history, so it
    stops rather than skip one."""


@dataclass(frozen=True, slots=True)
class PreparedFile:
    """An Avro file of backfill events and how many events it holds."""

    path: Path
    record_count: int


def prepare_backfill_file(source: Path, out_dir: Path) -> PreparedFile:
    """Write the events of source CSV `source` to `out_dir`/<month>.avro, deflate-compressed.

    Events are numbered and checked exactly as the replayer does, so each one has the same
    event ID as when it is replayed. A record that is not a valid event raises
    InvalidSourceRecordError naming it. The file appears only once complete.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{source.stem}.avro"
    partial = out_dir / f".{path.name}.partial"
    events = _CountedEvents(source)
    try:
        with partial.open("wb") as avro_file:
            fastavro.writer(
                avro_file, fastavro.parse_schema(load_event_schema()), events, codec="deflate"
            )
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
    return PreparedFile(path, events.count)


def prepare_backfill(sources: list[Path], out_dir: Path) -> list[PreparedFile]:
    """Prepare a file in `out_dir` for each of `sources`, then remove any other .avro file
    there, so out_dir holds exactly the current history: the upload mirrors it, and a month
    whose source is gone must not be loaded again."""
    prepared = [prepare_backfill_file(source, out_dir) for source in sources]
    current = {file.path for file in prepared}
    for path in out_dir.glob("*.avro"):
        if path not in current:
            path.unlink()
    return prepared


class _CountedEvents:
    """The backfill events of one source file, counting them as they are read."""

    def __init__(self, source: Path) -> None:
        self._source = source
        self.count = 0

    def __iter__(self) -> Iterator[dict[str, Any]]:
        for record_number, record in source_records(self._source):
            try:
                event = event_from_source_row(
                    record, self._source, record_number, IngestPath.BACKFILL
                )
            except InvalidEventError as error:
                raise InvalidSourceRecordError(
                    f"{self._source.name} record {record_number}: {error}"
                ) from error
            yield event
            self.count += 1


def main() -> None:
    """Prepare data/backfill/ from every source CSV in data/raw/."""
    sources = sorted(RAW_DATA_DIR.glob("*.csv"))
    if not sources:
        raise SystemExit("no CSV files in data/raw/: run `make data` first")
    for prepared in prepare_backfill(sources, BACKFILL_DIR):
        print(f"wrote {prepared.path.relative_to(REPO_ROOT)}: {prepared.record_count:,} events")


if __name__ == "__main__":
    main()
