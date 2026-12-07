"""Checks that the bronze events table holds exactly the event schema plus Pub/Sub metadata."""

import json
from typing import Any

from schemas.event import load_event_schema
from tests.paths import REPO_ROOT

BRONZE_EVENTS_SCHEMA = REPO_ROOT / "infra" / "terraform" / "schemas" / "bronze_events.json"

# The BigQuery column type each Avro type in the event schema lands as. A Pub/Sub BigQuery
# subscription writes an enum as the position of its symbol, so enums need INT64 columns
# (docs/adr/0002-bronze-stores-enum-positions.md).
BIGQUERY_TYPE_OF_AVRO = {"string": "STRING", "long": "INT64", "double": "FLOAT64", "enum": "INT64"}

# What the Pub/Sub BigQuery subscription adds with write_metadata; null for backfilled rows.
PUBSUB_METADATA_COLUMNS = [
    {"name": "subscription_name", "type": "STRING", "mode": "NULLABLE"},
    {"name": "message_id", "type": "STRING", "mode": "NULLABLE"},
    {"name": "publish_time", "type": "TIMESTAMP", "mode": "NULLABLE"},
    {"name": "attributes", "type": "JSON", "mode": "NULLABLE"},
]


def column_for(field: dict[str, Any]) -> dict[str, str]:
    """The bronze column an event-schema field should become."""
    avro_type = field["type"]
    mode = "REQUIRED"
    if isinstance(avro_type, list):  # ["null", T]: an optional field
        (avro_type,) = [member for member in avro_type if member != "null"]
        mode = "NULLABLE"
    if isinstance(avro_type, dict):
        avro_type = avro_type["type"]
    return {"name": field["name"], "type": BIGQUERY_TYPE_OF_AVRO[avro_type], "mode": mode}


def bronze_columns() -> list[dict[str, Any]]:
    """The columns in infra/terraform/schemas/bronze_events.json."""
    with BRONZE_EVENTS_SCHEMA.open(encoding="utf-8") as schema_file:
        return json.load(schema_file)


def test_bronze_columns_are_the_event_fields_then_the_pubsub_metadata() -> None:
    expected = [column_for(field) for field in load_event_schema()["fields"]]
    expected += PUBSUB_METADATA_COLUMNS

    actual = [{key: column[key] for key in ("name", "type", "mode")} for column in bronze_columns()]

    assert actual == expected


def test_every_bronze_column_has_a_description() -> None:
    assert all(column.get("description") for column in bronze_columns())


def enum_symbols(field_name: str) -> list[str]:
    (field,) = [f for f in load_event_schema()["fields"] if f["name"] == field_name]
    return field["type"]["symbols"]


def test_enum_symbols_keep_the_positions_bronze_already_stores() -> None:
    """Bronze stores symbol positions, so symbols may be appended but never reordered."""
    assert enum_symbols("event_type")[:4] == ["view", "cart", "remove_from_cart", "purchase"]
    assert enum_symbols("ingest_path")[:2] == ["stream", "backfill"]
