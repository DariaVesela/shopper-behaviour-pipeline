"""Integration test: the replayer publishes to the events topic of the Compose Kafka."""

import json
import uuid
from collections import defaultdict
from pathlib import Path

import pytest
from confluent_kafka import Consumer, Message, TopicPartition

from replayer.pacer import Pacer
from replayer.publisher import EventPublisher
from replayer.reader import EventReader
from replayer.replay import replay
from tests.integration.stack import TOPIC_PARTITIONS
from tests.source_files import row, write_source

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("stack_running")]

BOOTSTRAP = "localhost:9092"
TOPIC = "events"


def end_offsets(consumer: Consumer) -> list[TopicPartition]:
    partitions = []
    for partition in range(TOPIC_PARTITIONS[TOPIC]):
        _, high = consumer.get_watermark_offsets(TopicPartition(TOPIC, partition), timeout=10)
        partitions.append(TopicPartition(TOPIC, partition, high))
    return partitions


def consume(consumer: Consumer, start: list[TopicPartition], event_ids: set[str]) -> list[Message]:
    """Read from `start` until the messages for all of `event_ids` have arrived, or 30 polls in a
    row find none. Messages for other events (another replay may be running) are ignored."""
    consumer.assign(start)
    messages, empty_polls = [], 0
    remaining = set(event_ids)
    while remaining and empty_polls < 30:
        message = consumer.poll(1)
        if message is None:
            empty_polls += 1
            continue
        assert message.error() is None, message.error()
        event_id = json.loads(message.value())["event_id"]
        if event_id in event_ids:
            messages.append(message)
            remaining.discard(event_id)
    return messages


def test_n_events_in_give_n_messages_each_shoppers_on_one_partition_with_event_ts(
    tmp_path: Path,
) -> None:
    # A unique file name gives these events event IDs no earlier run has used.
    source = write_source(
        tmp_path,
        f"test-{uuid.uuid4().hex}.csv",
        [row(f"00:00:{second:02d}", user_id=str(1 + second % 7)) for second in range(40)],
    )
    consumer = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": f"test-{uuid.uuid4()}"})
    try:
        start = end_offsets(consumer)

        events = list(EventReader([source]))
        with EventPublisher(BOOTSTRAP, TOPIC) as publisher:
            sent = replay(events, publisher, Pacer(speed=None))

        messages = consume(consumer, start, {event["event_id"] for event in events})
    finally:
        consumer.close()

    assert sent == 40
    assert len(messages) == 40
    partitions_by_shopper = defaultdict(set)
    for message in messages:
        assert message.key() == str(json.loads(message.value())["user_id"]).encode()
        partitions_by_shopper[message.key()].add(message.partition())
        assert dict(message.headers())["event_ts"].isdigit()
    assert len(partitions_by_shopper) == 7
    assert all(len(partitions) == 1 for partitions in partitions_by_shopper.values())
