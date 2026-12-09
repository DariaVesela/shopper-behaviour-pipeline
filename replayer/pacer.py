"""Decide when each replayed event is due, so history replays at a chosen speed."""

import time
from collections.abc import Callable
from datetime import datetime


class Pacer:
    """Holds each event back until it is due.

    At `speed` s, an event is due at the replay's start plus its event-time distance from the
    first event, divided by s. Due times are fixed to that start rather than to the previous
    send, so a slow send is caught up afterwards instead of delaying every later event.
    `speed` None sends without waiting for event time. `max_rate` caps the events per second,
    either way.
    """

    def __init__(
        self,
        speed: float | None = None,
        max_rate: float | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        for name, value in (("speed", speed), ("max_rate", max_rate)):
            if value is not None and value <= 0:
                raise ValueError(f"{name} must be positive, not {value}")
        self._speed = speed
        self._min_gap = 1 / max_rate if max_rate else 0.0
        self._clock = clock
        self._sleep = sleep
        self._start: tuple[float, datetime] | None = None
        self._last_release: float | None = None

    def wait(self, event_time: datetime) -> None:
        """Return once the event at `event_time` is due."""
        now = self._clock()
        if self._start is None:
            self._start = (now, event_time)
        due = now
        if self._speed is not None:
            start_clock, start_event_time = self._start
            due = start_clock + (event_time - start_event_time).total_seconds() / self._speed
        if self._last_release is not None:
            due = max(due, self._last_release + self._min_gap)
        if due > now:
            self._sleep(due - now)
        self._last_release = max(now, due)
