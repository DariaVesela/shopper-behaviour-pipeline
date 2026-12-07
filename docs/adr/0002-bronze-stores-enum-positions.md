# Bronze stores enum fields as symbol positions

Status: accepted (2026-12-07)

## Context

`bronze.events` is written by a Pub/Sub BigQuery subscription that uses the topic schema (`schemas/event.avsc`, JSON encoding; see ADR 0001), and by the backfill. We tested on a throwaway topic, subscription and table in the project, publishing one Event serialised with fastavro's `json_writer`:

| Subscription mode | Table columns for `event_type`, `ingest_path` | Result |
| --- | --- | --- |
| Use topic schema | STRING | Subscription refused: "Incompatible schema type for field ingest_path: INTEGER vs. STRING" |
| Use topic schema | INTEGER | Row written: `event_type` = 2 for `remove_from_cart`, `ingest_path` = 0 for `stream` |
| Use table schema | STRING | No row written: the wrapped union values (`{"string": "runail"}`) do not fit the columns |

In the row that was written, union fields arrived unwrapped as plain values (`brand` = `runail`, `price` = 2.62, `category_code` null), and the metadata columns were filled. That answers the open question in ADR 0001.

So with the topic schema, an Avro enum lands as the position of its symbol, never as its name.

## Decision

- `event.avsc` keeps `event_type` and `ingest_path` as enums, so Pub/Sub keeps rejecting an event with an unknown event type.
- Their bronze columns are INT64 holding the symbol position. The backfill writes positions too, so both ingest paths land the same way.
- Silver turns positions back into names. A test checks that silver's mapping matches the symbol order in `event.avsc`.
- Enum symbols may be appended but never reordered or removed: every stored position would change meaning. `tests/test_bronze_schema.py` pins the current order.

## Consequences

- Bronze is less readable by hand: `event_type = 2` rather than `remove_from_cart`. The column descriptions list the positions.
- The backfill cannot load the Avro enum as BigQuery would by default (a STRING); it must write the position.
- Rejected alternative: plain strings in `event.avsc`. Bronze would be readable, but Pub/Sub would accept any event type, leaving only Python and silver to check the values.
