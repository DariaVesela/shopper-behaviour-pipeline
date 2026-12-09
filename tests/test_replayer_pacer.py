"""Tests for the replayer's pacing: when each event is due to be sent."""

from datetime import datetime, timedelta

import pytest

from replayer.pacer import Pacer

START = datetime(2019, 10, 1)
CLOCK_START = 1000.0  # an arbitrary monotonic reading


class FakeClock:
    """A monotonic clock that only moves when something sleeps or `advance` is called."""

    def __init__(self) -> None:
        self.now = CLOCK_START

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        assert seconds >= 0
        self.now += seconds

    def advance(self, seconds: float) -> None:
        self.now += seconds


def pace(pacer: Pacer, clock: FakeClock, offsets_seconds: list[float]) -> list[float]:
    """Wait for an event at each offset from START; return when each was released."""
    released = []
    for offset in offsets_seconds:
        pacer.wait(START + timedelta(seconds=offset))
        released.append(clock.now - CLOCK_START)
    return released


def test_at_speed_60_one_event_time_hour_replays_in_one_minute() -> None:
    clock = FakeClock()
    pacer = Pacer(speed=60, clock=clock, sleep=clock.sleep)

    released = pace(pacer, clock, [0, 600, 1800, 3600])

    assert released == [0, 10, 30, 60]


def test_a_slow_send_is_caught_up_rather_than_adding_to_every_later_wait() -> None:
    clock = FakeClock()
    pacer = Pacer(speed=60, clock=clock, sleep=clock.sleep)

    pacer.wait(START)
    clock.advance(15)  # sending the first event took 15 s, past the second's due time
    released = pace(pacer, clock, [600, 1200])

    assert released == [15, 20]


def test_max_rate_spaces_out_events_at_the_same_time() -> None:
    clock = FakeClock()
    pacer = Pacer(speed=60, max_rate=5, clock=clock, sleep=clock.sleep)

    released = pace(pacer, clock, [0, 0, 0, 0])

    assert released == pytest.approx([0, 0.2, 0.4, 0.6])


def test_fast_sends_without_waiting_for_event_time() -> None:
    clock = FakeClock()
    pacer = Pacer(speed=None, clock=clock, sleep=clock.sleep)

    released = pace(pacer, clock, [0, 3600, 86400])

    assert released == [0, 0, 0]


def test_fast_still_respects_max_rate() -> None:
    clock = FakeClock()
    pacer = Pacer(speed=None, max_rate=2, clock=clock, sleep=clock.sleep)

    released = pace(pacer, clock, [0, 3600, 86400])

    assert released == [0, 0.5, 1.0]


@pytest.mark.parametrize("arguments", [{"speed": 0}, {"speed": -1}, {"max_rate": 0}])
def test_a_speed_or_rate_that_is_not_positive_is_rejected(arguments: dict) -> None:
    with pytest.raises(ValueError, match="must be positive"):
        Pacer(**arguments)
