"""The replay command: replay a range of the source history into Kafka.

    uv run --group replayer python -m replayer --from 2019-10-01 --to 2019-10-02 --speed 60

or `make replay`. Ctrl-C stops it after flushing the events already sent.
"""

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from replayer.pacer import Pacer
from replayer.publisher import EventPublisher
from replayer.reader import EventReader
from replayer.replay import replay

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]


def positive(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError(f"must be positive, not {text}")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="replay", description="Replay the source history into Kafka as if it were now."
    )
    parser.add_argument(
        "--from",
        dest="start",
        type=datetime.fromisoformat,
        required=True,
        help="first event time to replay, UTC (e.g. 2019-10-01 or 2019-10-01T12:00)",
    )
    parser.add_argument(
        "--to",
        dest="end",
        type=datetime.fromisoformat,
        required=True,
        help="event time to stop before, UTC",
    )
    pace = parser.add_mutually_exclusive_group()
    pace.add_argument(
        "--speed",
        type=positive,
        default=60,
        help="event time passes this many times faster than real time (default 60)",
    )
    pace.add_argument(
        "--fast", action="store_true", help="send as fast as possible, ignoring event time"
    )
    parser.add_argument("--max-rate", type=positive, help="send at most this many events a second")
    parser.add_argument("--source-dir", type=Path, default=REPO_ROOT / "data" / "raw")
    parser.add_argument("--bootstrap-servers", default="localhost:9092")
    parser.add_argument("--topic", default="events")
    args = parser.parse_args(argv)
    if args.end <= args.start:
        parser.error("--to must be after --from")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    sources = sorted(args.source_dir.glob("*.csv"))
    if not sources:
        sys.exit(f"no CSV files in {args.source_dir}: run `make data` first")
    reader = EventReader(sources, start=args.start, end=args.end)
    pacer = Pacer(speed=None if args.fast else args.speed, max_rate=args.max_rate)
    try:
        with EventPublisher(args.bootstrap_servers, args.topic) as publisher:
            replay(reader, publisher, pacer)
    except KeyboardInterrupt:
        logger.info("stopped by Ctrl-C")
        return 130
    if reader.invalid_record_count:
        logger.warning("skipped %d invalid records", reader.invalid_record_count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
