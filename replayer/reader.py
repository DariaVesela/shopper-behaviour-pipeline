"""Turn the source CSV files into one event-time-ordered stream of events.

The files are streamed and merged, never loaded whole, so memory stays flat on 20M rows.
"""

import heapq
import logging
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from schemas.event import EVENT_TIME_FORMAT, IngestPath, InvalidEventError
from schemas.source_row import event_from_source_row, source_records

logger = logging.getLogger(__name__)


class UnsortedSourceError(ValueError):
    """A source file whose events are not in event-time order, so it cannot be merged."""


class EventReader:
    """The events in source CSV files, in event-time order across all of them.

    Each file must already be in event-time order; an event earlier than the one before it in
    the same file raises UnsortedSourceError. Events at the same time come in order of
    file name, then record. Records that are not valid events are logged as warnings and
    skipped; `invalid_record_count` says how many in the latest read.

    `start` and `end` limit the events to start <= event time < end; a naive datetime is taken
    as UTC. Records before `start` are skipped without being checked (so the order check only
    covers the range), and a file is not read past `end`.
    """

    def __init__(
        self,
        paths: Iterable[Path],
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> None:
        self._paths = sorted(paths, key=lambda path: path.name)
        self._start = _as_event_time(start)
        self._end = _as_event_time(end)
        self.invalid_record_count = 0

    def __iter__(self) -> Iterator[dict[str, Any]]:
        self.invalid_record_count = 0
        files = [self._read_file(path, position) for position, path in enumerate(self._paths)]
        for _, _, _, event in heapq.merge(*files):
            yield event

    def _read_file(
        self, path: Path, file_position: int
    ) -> Iterator[tuple[str, int, int, dict[str, Any]]]:
        """One file's events, each with the sort key the merge orders them by."""
        previous_time = None
        for record_number, record in source_records(path):
            # Records before the range are skipped unchecked: checking each costs far more
            # than reading it, and a replay often starts months into the files.
            if self._start is not None and (record["event_time"] or "") < self._start:
                continue
            try:
                event = event_from_source_row(record, path, record_number, IngestPath.STREAM)
            except InvalidEventError as error:
                self.invalid_record_count += 1
                logger.warning("skipped %s record %d: %s", path.name, record_number, error)
                continue
            event_time = event["event_time"]
            if previous_time is not None and event_time < previous_time:
                raise UnsortedSourceError(
                    f"{path.name} record {record_number} ({event_time}) is earlier than the "
                    f"record before it ({previous_time}); each file must be in event-time order"
                )
            previous_time = event_time
            if self._end is not None and event_time >= self._end:
                return
            yield event_time, file_position, record_number, event


def _as_event_time(moment: datetime | None) -> str | None:
    """`moment` as event-time text, which valid event times compare against in time order."""
    if moment is None:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment.strftime(EVENT_TIME_FORMAT)
