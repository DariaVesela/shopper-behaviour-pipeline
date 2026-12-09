"""Publish events to the Kafka events topic."""

import logging
from types import TracebackType
from typing import Any, Self

from confluent_kafka import KafkaError, Message, Producer

from replayer.message import kafka_message

logger = logging.getLogger(__name__)

# How long closing waits for messages still in flight before giving up on them.
FLUSH_TIMEOUT_SECONDS = 30


class DeliveryError(RuntimeError):
    """Some events were not delivered to Kafka."""


class EventPublisher:
    """Sends events to a Kafka topic, each message keyed by shopper with an event_ts header.

    The producer waits for every in-sync replica (acks=all) and is idempotent, so a retried
    send is not written twice. Use it as a context manager: leaving the block, even on
    Ctrl-C, flushes the messages still in flight, then raises DeliveryError if any failed.
    """

    def __init__(self, bootstrap_servers: str, topic: str) -> None:
        self._topic = topic
        self._producer = Producer(
            {
                "bootstrap.servers": bootstrap_servers,
                "acks": "all",
                "enable.idempotence": True,
                "linger.ms": 20,
            }
        )
        self.failed = 0

    def publish(self, event: dict[str, Any]) -> None:
        message = kafka_message(event)
        while True:
            try:
                self._producer.produce(
                    self._topic,
                    key=message.key,
                    value=message.value,
                    headers=list(message.headers),  # confluent-kafka rejects a tuple
                    on_delivery=self._on_delivery,
                )
                break
            except BufferError:
                # The local queue is full: let deliveries drain it, then try again.
                self._producer.poll(1)
        self._producer.poll(0)

    def _on_delivery(self, error: KafkaError | None, _message: Message) -> None:
        if error is not None:
            self.failed += 1
            logger.error("event not delivered: %s", error)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        unsent = self._producer.flush(FLUSH_TIMEOUT_SECONDS)
        if unsent or self.failed:
            error = DeliveryError(
                f"{self.failed} events failed and {unsent} were still unsent after "
                f"{FLUSH_TIMEOUT_SECONDS} s"
            )
            if exc is None:
                raise error
            logger.error("%s", error)
