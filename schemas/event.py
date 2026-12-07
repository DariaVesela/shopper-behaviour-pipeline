"""The event schema shared by the replayer, backfill and Beam, and a validator for it.

Every component validates events here; none re-declares the fields.
"""

import json
from collections.abc import Mapping
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Any

from fastavro import parse_schema
from fastavro.validation import ValidationError, validate

EVENT_SCHEMA_PATH = Path(__file__).with_name("event.avsc")


# Event times as the source data writes them, e.g. "2019-10-01 00:00:05 UTC". Text in this exact
# form sorts in time order. The schema types event_time as a plain string; source rows are
# checked against this format when they are read (schemas/source_row.py).
EVENT_TIME_FORMAT = "%Y-%m-%d %H:%M:%S UTC"


class IngestPath(StrEnum):
    """How an event entered the pipeline; members compare equal to an event's value."""

    STREAM = "stream"
    BACKFILL = "backfill"


class EventType(StrEnum):
    """The event types in the event schema; members compare equal to an event's value."""

    VIEW = "view"
    CART_ADD = "cart"
    CART_REMOVAL = "remove_from_cart"
    PURCHASE = "purchase"


class InvalidEventError(ValueError):
    """An event that does not match the event schema.

    `field` names the first bad field, or is None when the source row as a whole is wrong.
    """

    def __init__(self, field: str | None, reason: str) -> None:
        super().__init__(f"invalid event: {reason}")
        self.field = field


def load_event_schema() -> dict[str, Any]:
    """Return the Avro event schema as a JSON-decoded dict."""
    with EVENT_SCHEMA_PATH.open(encoding="utf-8") as schema_file:
        return json.load(schema_file)


@cache
def _parsed_event_schema() -> dict[str, Any]:
    return parse_schema(load_event_schema())


@cache
def _event_field_names() -> frozenset[str]:
    return frozenset(field["name"] for field in load_event_schema()["fields"])


def validate_event(event: Mapping[str, Any]) -> None:
    """Check `event` against the event schema; raise InvalidEventError naming the bad field.

    Only the first bad field is reported. Fields not in the schema are rejected (and checked
    first), so a misspelt field is named as such rather than passing or showing as missing.
    """
    unknown = sorted(event.keys() - _event_field_names())
    if unknown:
        raise InvalidEventError(unknown[0], f"unknown field {unknown[0]!r}")
    try:
        validate(event, _parsed_event_schema(), raise_errors=True)
    except ValidationError as error:
        first = error.errors[0]
        # fastavro names the field by its full path, e.g. "shopper_pipeline.Event.user_id".
        field = first.field.rsplit(".", 1)[-1]
        if field not in event:
            raise InvalidEventError(field, f"required field {field!r} is missing") from error
        raise InvalidEventError(
            field, f"field {field!r} has invalid value {first.datum!r}"
        ) from error
