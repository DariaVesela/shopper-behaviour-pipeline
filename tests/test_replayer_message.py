"""Tests for turning an event into the Kafka message the replayer publishes."""

import io
import json

from fastavro import json_reader, parse_schema

from replayer.message import kafka_message
from schemas.event import load_event_schema

EVENT = {
    "event_id": "0f8e2a",
    "event_time": "2019-10-01 00:00:01 UTC",
    "event_type": "cart",
    "product_id": 5802432,
    "category_id": 1487580005092295511,
    "category_code": None,
    "brand": "shiseido",
    "price": 9.99,
    "user_id": 463240011,
    "user_session": None,
    "ingest_path": "stream",
}


def test_the_message_is_keyed_by_shopper_so_their_events_share_a_partition() -> None:
    assert kafka_message(EVENT).key == b"463240011"


def test_the_event_ts_header_is_the_event_time_in_epoch_milliseconds() -> None:
    # 2019-10-01 00:00:01 UTC
    assert kafka_message(EVENT).headers == (("event_ts", b"1569888001000"),)


def test_the_value_is_avro_json_that_decodes_back_to_the_event() -> None:
    value = kafka_message(EVENT).value

    wire = json.loads(value)
    decoded = next(json_reader(io.StringIO(value.decode()), parse_schema(load_event_schema())))

    assert wire["brand"] == {"string": "shiseido"}
    assert wire["category_code"] is None
    assert decoded == EVENT
