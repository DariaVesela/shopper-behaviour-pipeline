"""Turn an event into the Kafka message the replayer publishes to the events topic."""

from dataclasses import dataclass
from typing import Any

from schemas.event import encode_avro_json, parse_event_time


@dataclass(frozen=True, slots=True)
class KafkaMessage:
    """One message for the events topic."""

    key: bytes
    value: bytes
    headers: tuple[tuple[str, bytes], ...]


def kafka_message(event: dict[str, Any]) -> KafkaMessage:
    """The message for `event`.

    It is keyed by shopper, so each shopper's events stay in order on one partition. The value
    is Avro-JSON, as Pub/Sub needs it (ADR 0001). The `event_ts` header carries the event time
    in epoch milliseconds, which Beam uses as the event's timestamp.
    """
    return KafkaMessage(
        key=str(event["user_id"]).encode(),
        value=encode_avro_json(event),
        headers=(("event_ts", str(event_time_millis(event["event_time"])).encode()),),
    )


def event_time_millis(event_time: str) -> int:
    """An event time in EVENT_TIME_FORMAT as epoch milliseconds."""
    return int(parse_event_time(event_time).timestamp()) * 1000
