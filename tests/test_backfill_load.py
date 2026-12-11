"""Tests for the BigQuery script that loads the backfill files into bronze."""

import re
from dataclasses import dataclass

import pytest

from backfill.load import (
    BACKFILL_FILES,
    MissingCountError,
    load_backfill,
    load_script,
    query_job_config,
)

TABLE = "test-project.bronze.events"
FILES = "gs://test-project-data/backfill/*.avro"


def statements(script: str) -> list[str]:
    """The script's statements, whitespace collapsed, without the trailing semicolons."""
    return [" ".join(part.split()) for part in script.split(";") if part.strip()]


def test_the_old_backfill_is_replaced_in_one_transaction_and_stream_rows_are_kept() -> None:
    script = statements(load_script(TABLE))

    kinds = [statement.split()[0] for statement in script]
    assert kinds == ["BEGIN", "DELETE", "INSERT", "COMMIT"]
    # ingest_path is stored as its position in event.avsc: stream = 0, backfill = 1.
    assert script[1] == f"DELETE FROM `{TABLE}` WHERE ingest_path = 1"


def test_the_files_are_read_through_an_external_table_defined_for_the_job() -> None:
    files = query_job_config(FILES).table_definitions[BACKFILL_FILES]

    assert files.source_format == "AVRO"
    assert files.source_uris == [FILES]
    assert f"FROM {BACKFILL_FILES}" in load_script(TABLE)


def test_the_job_is_capped_well_above_a_reruns_cost_so_a_mistake_cannot_bill_much_more() -> None:
    # A re-run of the full history bills about 4.3 GB.
    assert query_job_config(FILES).maximum_bytes_billed == 10 * 1024**3


def test_enum_names_become_their_event_schema_positions_and_an_unknown_name_fails() -> None:
    insert = statements(load_script(TABLE))[2]

    for name, position in [("view", 0), ("cart", 1), ("remove_from_cart", 2), ("purchase", 3)]:
        assert f"WHEN '{name}' THEN {position}" in insert
    assert insert.count("ELSE ERROR(") == 2


def test_a_file_row_not_marked_backfill_fails_the_load_so_a_rerun_cannot_double_it() -> None:
    insert = statements(load_script(TABLE))[2]

    assert "CASE ingest_path WHEN 'backfill' THEN 1 ELSE ERROR(" in insert
    assert "WHEN 'stream'" not in insert


def test_only_the_event_fields_are_inserted_so_the_pubsub_metadata_stays_null() -> None:
    insert = statements(load_script(TABLE))[2]

    columns = re.match(rf"INSERT INTO `{re.escape(TABLE)}` \(([^)]*)\)", insert)
    assert columns is not None
    assert columns.group(1).split(", ") == [
        "event_id",
        "ingest_path",
        "event_time",
        "event_type",
        "product_id",
        "category_id",
        "category_code",
        "brand",
        "price",
        "user_id",
        "user_session",
    ]


@dataclass
class FakeJob:
    statement_type: str
    num_dml_affected_rows: int | None = None
    job_id: str = "script"

    def result(self) -> None:
        pass


class FakeClient:
    """Runs nothing; the script's statement jobs are the given `children`."""

    def __init__(self, children: list[FakeJob]) -> None:
        self.children = children

    def query(self, _sql: str, job_config: object) -> FakeJob:
        return FakeJob("SCRIPT")

    def list_jobs(self, parent_job: str) -> list[FakeJob]:
        return self.children


def test_the_load_reports_the_rows_its_delete_and_insert_affected() -> None:
    client = FakeClient([FakeJob("COMMIT_TRANSACTION"), FakeJob("INSERT", 7), FakeJob("DELETE", 5)])

    assert load_backfill(client, TABLE, FILES) == (5, 7)


def test_a_missing_count_fails_rather_than_reporting_zero_and_says_the_load_committed() -> None:
    client = FakeClient([FakeJob("DELETE", 5)])

    with pytest.raises(MissingCountError, match=r"INSERT.*committed"):
        load_backfill(client, TABLE, FILES)
