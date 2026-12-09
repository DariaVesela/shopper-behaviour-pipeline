"""Replay events into Kafka, each once the Pacer says it is due."""

import logging
import time
from collections.abc import Iterable
from typing import Any

from replayer.pacer import Pacer
from replayer.publisher import EventPublisher
from schemas.event import parse_event_time

logger = logging.getLogger(__name__)

LOG_EVERY_SECONDS = 5.0


def replay(
    events: Iterable[dict[str, Any]],
    publisher: EventPublisher,
    pacer: Pacer,
) -> int:
    """Publish `events` in order, each once `pacer` says it is due; return how many.

    Logs the throughput and the event time reached every LOG_EVERY_SECONDS.
    """
    sent = 0
    started = last_log = time.monotonic()
    sent_at_last_log = 0
    try:
        for event in events:
            pacer.wait(parse_event_time(event["event_time"]))
            publisher.publish(event)
            sent += 1
            now = time.monotonic()
            if now - last_log >= LOG_EVERY_SECONDS:
                rate = (sent - sent_at_last_log) / (now - last_log)
                logger.info(
                    "sent %d events (%.0f/s), event time %s", sent, rate, event["event_time"]
                )
                last_log, sent_at_last_log = now, sent
    finally:
        # Also on Ctrl-C, so a stopped replay still says how far it got.
        logger.info("sent %d events in %.1f s", sent, time.monotonic() - started)
    return sent
