"""Profile the source CSV files in data/raw/ and write docs/data-profile.md.

Run with `make profile` after `make data`.
"""

import csv
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from schemas.event import IngestPath, InvalidEventError
from schemas.source_row import SOURCE_COLUMNS, event_from_source_row

REPO_ROOT = Path(__file__).resolve().parents[1]
RAW_DATA_DIR = REPO_ROOT / "data" / "raw"
PROFILE_PATH = REPO_ROOT / "docs" / "data-profile.md"

# The profile lists this many invalid rows as examples; the count covers them all.
INVALID_ROW_EXAMPLES = 20


@dataclass(frozen=True, slots=True)
class FileProfile:
    """One source file: its data rows, event-time range and whether rows are in time order."""

    name: str
    rows: int
    first_event_time: str | None
    last_event_time: str | None
    sorted_by_event_time: bool


@dataclass(frozen=True, slots=True)
class InvalidRow:
    """A source row that is not a valid event, and the first reason why."""

    file: str
    record_number: int
    field: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class WholeDataCounts:
    """Counts over every row of every file at once."""

    # Rows per event type, most common first.
    event_types: dict[str, int]
    # Rows with an empty value, per source column.
    null_counts: dict[str, int]
    rows_priced_at_or_below_zero: int
    # Rows that repeat an earlier row exactly, across all files.
    exact_duplicate_rows: int
    shoppers: int
    source_sessions: int
    # Purchases in a source session with no Cart add at or before them. A Cart add in the same
    # second counts as before, as in the shopper-type rules' funnel order.
    purchases_without_earlier_cart_add: int


@dataclass(frozen=True, slots=True)
class DataProfile:
    """What the source files hold, file by file and overall."""

    files: list[FileProfile]
    invalid_row_count: int
    # The first INVALID_ROW_EXAMPLES invalid rows, in file order.
    invalid_rows: list[InvalidRow]
    counts: WholeDataCounts

    @property
    def rows(self) -> int:
        """Data rows across every file."""
        return sum(file.rows for file in self.files)


def profile_source_files(paths: Iterable[Path]) -> DataProfile:
    """Profile the source CSV files at `paths`, in that order."""
    paths = list(paths)
    invalid = _InvalidRows()
    files = [_profile_file(path, invalid) for path in paths]
    return DataProfile(
        files=files,
        invalid_row_count=invalid.count,
        invalid_rows=invalid.examples,
        counts=_whole_data_counts(paths),
    )


@dataclass(slots=True)
class _InvalidRows:
    """A running count of invalid rows, keeping only the first few as examples."""

    count: int = 0
    examples: list[InvalidRow] = field(default_factory=list)

    def add(self, invalid_row: InvalidRow) -> None:
        self.count += 1
        if len(self.examples) < INVALID_ROW_EXAMPLES:
            self.examples.append(invalid_row)


def _whole_data_counts(paths: list[Path]) -> WholeDataCounts:
    """The counts that need every row at once, computed in DuckDB straight from the files."""
    with duckdb.connect() as connection:
        # Every column as text, as written in the files; empty values read as NULL.
        connection.read_csv(
            [str(path) for path in paths], header=True, all_varchar=True
        ).create_view("source")

        def first_row(sql: str) -> tuple:
            return connection.execute(sql).fetchone()

        total, *nulls = first_row(
            "SELECT count(*), "
            + ", ".join(f"count(*) - count({column})" for column in SOURCE_COLUMNS)
            + " FROM source"
        )
        (distinct_rows,) = first_row("SELECT count(*) FROM (SELECT DISTINCT * FROM source)")
        event_types = connection.execute(
            "SELECT event_type, count(*) AS n FROM source GROUP BY event_type "
            "ORDER BY n DESC, event_type"
        ).fetchall()
        return WholeDataCounts(
            event_types=dict(event_types),
            null_counts=dict(zip(SOURCE_COLUMNS, nulls, strict=True)),
            rows_priced_at_or_below_zero=first_row(
                "SELECT count(*) FROM source WHERE TRY_CAST(price AS DOUBLE) <= 0"
            )[0],
            exact_duplicate_rows=total - distinct_rows,
            shoppers=first_row("SELECT count(DISTINCT user_id) FROM source")[0],
            source_sessions=first_row("SELECT count(DISTINCT user_session) FROM source")[0],
            purchases_without_earlier_cart_add=first_row(
                """
                SELECT count(*) FROM source AS purchase
                WHERE purchase.event_type = 'purchase'
                  AND purchase.user_session IS NOT NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM source AS cart_add
                    WHERE cart_add.event_type = 'cart'
                      AND cart_add.user_session = purchase.user_session
                      AND cart_add.event_time <= purchase.event_time
                  )
                """
            )[0],
        )


def _profile_file(path: Path, invalid: _InvalidRows) -> FileProfile:
    """Read one file in a single pass, adding its rows that are not valid events to `invalid`.

    One pass does both jobs because the files are large. The time range and order cover only
    valid rows, whose event times are in EVENT_TIME_FORMAT and so compare as text in time order.
    """
    rows = 0
    first = last = previous = None
    in_order = True
    with path.open(newline="", encoding="utf-8") as source:
        for record_number, record in enumerate(csv.DictReader(source), start=1):
            rows += 1
            try:
                event = event_from_source_row(record, path, record_number, IngestPath.BACKFILL)
            except InvalidEventError as error:
                invalid.add(InvalidRow(path.name, record_number, error.field, str(error)))
                continue
            event_time = event["event_time"]
            if previous is not None and event_time < previous:
                in_order = False
            previous = event_time
            first = event_time if first is None else min(first, event_time)
            last = event_time if last is None else max(last, event_time)
    return FileProfile(path.name, rows, first, last, in_order)


def render_profile(profile: DataProfile) -> str:
    """Return the profile as the Markdown of docs/data-profile.md."""
    total_rows = profile.rows
    counts = profile.counts
    files = sorted(profile.files, key=lambda file: file.first_event_time or "")
    lines = [
        "# Source data profile",
        "",
        "Written by `make profile` from the files in `data/raw/`; rerun it rather than editing "
        "this file.",
        "",
        "## Files",
        "",
        "| File | Rows | First event | Last event | In event-time order |",
        "| --- | ---: | --- | --- | --- |",
        *(
            f"| {file.name} | {file.rows:,} | {file.first_event_time} | {file.last_event_time} "
            f"| {'yes' if file.sorted_by_event_time else 'no'} |"
            for file in files
        ),
        f"| **All files** | {total_rows:,} | | | |",
        "",
        "## Event types",
        "",
        "| Event type | Rows | Share |",
        "| --- | ---: | ---: |",
        *(
            f"| {event_type} | {rows:,} | {_percent(rows, total_rows)} |"
            for event_type, rows in counts.event_types.items()
        ),
        "",
        "## Empty values",
        "",
        "| Column | Rows empty | Share |",
        "| --- | ---: | ---: |",
        *(
            f"| `{column}` | {empty:,} | {_percent(empty, total_rows)} |"
            for column, empty in counts.null_counts.items()
        ),
        "",
        "## Other counts",
        "",
        "| Count | Value |",
        "| --- | ---: |",
        f"| Distinct shoppers (`user_id`) | {counts.shoppers:,} |",
        f"| Distinct source sessions (`user_session`) | {counts.source_sessions:,} |",
        f"| Rows priced at or below 0 | {counts.rows_priced_at_or_below_zero:,} |",
        f"| Rows that repeat an earlier row exactly | {counts.exact_duplicate_rows:,} |",
        f"| Purchases | {counts.event_types.get('purchase', 0):,} |",
        "| Purchases with no Cart add at or before them in their source session | "
        f"{counts.purchases_without_earlier_cart_add:,} |",
        "",
        "## Event schema check",
        "",
        *_schema_check_lines(profile),
        "",
        "## Issues silver must handle",
        "",
        *(f"- {issue}" for issue in _silver_issues(profile) or ["None found."]),
        "",
    ]
    return "\n".join(lines)


def _percent(part: int, whole: int) -> str:
    """`part` as a share of `whole`; a share that would round to 0.0% shows as <0.1%."""
    if not whole:
        return "-"
    share = f"{part / whole:.1%}"
    return "<0.1%" if part and share == "0.0%" else share


def _counted(count: int, singular: str = "row", plural: str = "rows") -> str:
    """`count` followed by `singular` or `plural` to match, e.g. "1 row" or "2 rows"."""
    return f"{count:,} {singular if count == 1 else plural}"


def _schema_check_lines(profile: DataProfile) -> list[str]:
    if not profile.invalid_row_count:
        return ["Every row is a valid event under `schemas/event.avsc`."]
    return [
        f"{_counted(profile.invalid_row_count)} fail the event schema. "
        f"The first {len(profile.invalid_rows)}:",
        "",
        "| File | Record | Reason |",
        "| --- | ---: | --- |",
        *(f"| {bad.file} | {bad.record_number} | {bad.reason} |" for bad in profile.invalid_rows),
    ]


def _silver_issues(profile: DataProfile) -> list[str]:
    """One line per data-quality problem found, saying what silver has to do about it."""
    counts = profile.counts
    issues = []
    if profile.invalid_row_count:
        issues.append(
            f"{_counted(profile.invalid_row_count, 'row fails', 'rows fail')} the event schema; "
            "they never reach bronze, so silver will not see them."
        )
    issues += [
        f"{file.name} is not in event-time order: anything reading it in order (the replayer) "
        "must sort it, and silver must never rely on file order."
        for file in profile.files
        if not file.sorted_by_event_time
    ]
    if counts.rows_priced_at_or_below_zero:
        issues.append(
            f"{_counted(counts.rows_priced_at_or_below_zero, 'row is', 'rows are')} priced at or "
            "below 0: treat the price as missing and leave it out of category reference prices, "
            "as the shopper-type rules already do."
        )
    if counts.exact_duplicate_rows:
        issues.append(
            f"{_counted(counts.exact_duplicate_rows, 'row repeats', 'rows repeat')} an earlier row "
            "exactly. Each has its own event ID (a different record number), so deduplicating "
            "by event ID keeps them: decide whether silver also drops repeats by content."
        )
    issues += [
        f"`{column}` is empty in {_counted(empty)} ({_percent(empty, profile.rows)}): "
        "silver must allow nulls there."
        for column, empty in counts.null_counts.items()
        if empty
    ]
    if counts.purchases_without_earlier_cart_add:
        purchases = counts.purchases_without_earlier_cart_add
        issues.append(
            f"{_counted(purchases, 'Purchase has', 'Purchases have')}"
            " no Cart add at or before them in their source session: views before buying stop at "
            "the first Cart add or Purchase, whichever comes first, as in the shopper-type rules."
        )
    return issues


def main() -> None:
    """Profile every CSV file in data/raw/ and write docs/data-profile.md."""
    paths = sorted(RAW_DATA_DIR.glob("*.csv"))
    if not paths:
        raise SystemExit("no CSV files in data/raw/: run `make data` first")
    PROFILE_PATH.write_text(render_profile(profile_source_files(paths)), encoding="utf-8")
    print(f"wrote {PROFILE_PATH.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
