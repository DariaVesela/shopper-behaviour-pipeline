"""Load the backfill Avro files from the data bucket into bronze.events, replacing any earlier
backfill.

Run with `make backfill-load`, after `make backfill-prepare`. It uses your application-default
login (`gcloud auth application-default login`).

One BigQuery script does it, in a transaction, so a failed script leaves the old backfill in place:
it deletes the backfill rows (the only delete allowed in bronze), then inserts every event from
the files, read through an external table defined for the job. It is a query rather than a free
load job because bronze stores `event_type` and `ingest_path` as their event.avsc positions
(ADR 0002), while BigQuery reads the files' enums as names; the insert turns each name into its
position.

Cost: the insert reads the files once (about 1.1 GB). bronze.events is partitioned by the day rows
arrived and has no partition column, so the delete cannot be limited to the backfill's
partitions; clustering by ingest_path keeps it to the blocks holding backfill rows, but a delete
bills the whole rows it removes, so a re-run bills about 4.3 GB in all (measured on the full
history). That is under 0.5% of BigQuery's free 1 TB of queries a month; the job is capped at
10 GiB, so a mistake fails rather than billing much more.
"""

import argparse
import logging

from google.cloud import bigquery

from schemas.event import IngestPath, enum_positions, load_event_schema

logger = logging.getLogger(__name__)

# The name the script reads the Avro files by: an external table defined only for the job.
BACKFILL_FILES = "backfill_files"

# The most the job may bill. A re-run of the full history bills about 4.3 GB, so this stops a
# mistake (a wildcard matching more files, a doubled backfill) before it bills much more.
MAX_BYTES_BILLED = 10 * 1024**3


def query_job_config(files: str) -> bigquery.QueryJobConfig:
    """The job settings for the load script: BACKFILL_FILES is the Avro `files` (a gs:// URI,
    which may end in a wildcard), and the job bills at most MAX_BYTES_BILLED. BigQuery has no
    temporary external table in a script, so the job defines it."""
    external = bigquery.ExternalConfig("AVRO")
    external.source_uris = [files]
    return bigquery.QueryJobConfig(
        table_definitions={BACKFILL_FILES: external}, maximum_bytes_billed=MAX_BYTES_BILLED
    )


def load_script(table: str) -> str:
    """The BigQuery script that replaces the backfill rows of `table` with the events in
    BACKFILL_FILES."""
    fields = [field["name"] for field in load_event_schema()["fields"]]
    values = ",\n    ".join(_bronze_value(field) for field in fields)
    return f"""
BEGIN TRANSACTION;

DELETE FROM `{table}` WHERE ingest_path = {_BACKFILL};

INSERT INTO `{table}` ({", ".join(fields)})
SELECT
    {values}
FROM {BACKFILL_FILES};

COMMIT TRANSACTION;
"""


_BACKFILL = enum_positions("ingest_path")[IngestPath.BACKFILL]


def _bronze_value(field: str) -> str:
    """The SELECT expression for `field`. An enum name becomes its position, as bronze stores
    it; an unknown name fails the whole script rather than load as null. ingest_path must be
    backfill: a row loaded as stream would survive the next run's delete and be doubled."""
    if field == "ingest_path":
        positions = {IngestPath.BACKFILL.value: _BACKFILL}
    elif field == "event_type":
        positions = enum_positions(field)
    else:
        return field
    cases = " ".join(f"WHEN '{symbol}' THEN {position}" for symbol, position in positions.items())
    error = f"ERROR(CONCAT('unexpected {field}: ', {field}))"
    return f"CASE {field} {cases} ELSE {error} END AS {field}"


class MissingCountError(RuntimeError):
    """BigQuery did not report how many rows a statement of the load script affected. It is
    checked after the script, so the load itself has committed."""


def load_backfill(client: bigquery.Client, table: str, files: str) -> tuple[int, int]:
    """Run the load script; return how many backfill rows were deleted and inserted."""
    job = client.query(load_script(table), job_config=query_job_config(files))
    job.result()
    counts = {
        child.statement_type: child.num_dml_affected_rows
        for child in client.list_jobs(parent_job=job.job_id)
    }
    for statement in ("DELETE", "INSERT"):
        if counts.get(statement) is None:
            raise MissingCountError(
                f"BigQuery reported no row count for the {statement}; the load committed, "
                "so check bronze's backfill rows by query"
            )
    return counts["DELETE"], counts["INSERT"]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Replace the backfill rows in bronze.events with the events in the files."
    )
    parser.add_argument("--table", required=True, help="project.dataset.table to load into")
    parser.add_argument("--files", required=True, help="gs:// URI of the Avro files")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    client = bigquery.Client(project=bigquery.TableReference.from_string(args.table).project)
    deleted, inserted = load_backfill(client, args.table, args.files)
    logger.info("deleted %d earlier backfill rows from %s", deleted, args.table)
    logger.info("loaded %d backfill rows from %s", inserted, args.files)


if __name__ == "__main__":
    main()
