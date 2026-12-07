"""Tests for the source data profile."""

import csv
from pathlib import Path

from schemas.source_row import SOURCE_COLUMNS
from scripts.data_profile import FileProfile, profile_source_files, render_profile


def row(time: str, event_type: str = "view", **changes: str) -> list[str]:
    """A source row at `time` (HH:MM:SS on 2019-10-01); `changes` overrides other columns."""
    values = {
        "event_time": f"2019-10-01 {time} UTC",
        "event_type": event_type,
        "product_id": "100",
        "category_id": "1487580005134238553",
        "category_code": "",
        "brand": "runail",
        "price": "5.00",
        "user_id": "1",
        "user_session": "s1",
    } | changes
    return [values[column] for column in SOURCE_COLUMNS]


def write_source(folder: Path, name: str, rows: list[list[str]]) -> Path:
    path = folder / name
    with path.open("w", newline="", encoding="utf-8") as source:
        writer = csv.writer(source)
        writer.writerow(SOURCE_COLUMNS)
        writer.writerows(rows)
    return path


def test_each_file_has_its_rows_date_range_and_whether_it_is_sorted(tmp_path: Path) -> None:
    sorted_file = write_source(tmp_path, "2019-Oct.csv", [row("00:00:01"), row("00:00:02")])
    unsorted_file = write_source(
        tmp_path, "2019-Nov.csv", [row("00:00:05"), row("00:00:03"), row("00:00:09")]
    )

    profile = profile_source_files([sorted_file, unsorted_file])

    assert profile.files == [
        FileProfile("2019-Oct.csv", 2, "2019-10-01 00:00:01 UTC", "2019-10-01 00:00:02 UTC", True),
        FileProfile("2019-Nov.csv", 3, "2019-10-01 00:00:03 UTC", "2019-10-01 00:00:09 UTC", False),
    ]


def test_every_row_is_checked_against_the_event_schema(tmp_path: Path) -> None:
    source = write_source(
        tmp_path,
        "2019-Oct.csv",
        [row("00:00:01"), row("00:00:02", "click"), row("00:00:03", product_id="")],
    )

    profile = profile_source_files([source])

    assert profile.invalid_row_count == 2
    assert [(bad.file, bad.record_number, bad.field) for bad in profile.invalid_rows] == [
        ("2019-Oct.csv", 2, "event_type"),
        ("2019-Oct.csv", 3, "product_id"),
    ]


def test_the_event_type_distribution_covers_every_file(tmp_path: Path) -> None:
    october = write_source(tmp_path, "2019-Oct.csv", [row("00:00:01"), row("00:00:02", "cart")])
    november = write_source(
        tmp_path, "2019-Nov.csv", [row("00:00:03"), row("00:00:04", "purchase")]
    )

    profile = profile_source_files([october, november])

    assert profile.counts.event_types == {"view": 2, "cart": 1, "purchase": 1}


def test_empty_values_are_counted_per_column(tmp_path: Path) -> None:
    source = write_source(
        tmp_path,
        "2019-Oct.csv",
        [
            row("00:00:01", category_code="makeup.lipstick"),
            row("00:00:02", brand="", user_session=""),
            row("00:00:03", brand=""),
            row("00:00:04", brand=""),
        ],
    )

    profile = profile_source_files([source])

    assert profile.counts.null_counts["category_code"] == 3
    assert profile.counts.null_counts["brand"] == 3
    assert profile.counts.null_counts["user_session"] == 1
    assert profile.counts.null_counts["event_time"] == 0


def test_rows_priced_0_or_below_and_exact_duplicates_are_counted(tmp_path: Path) -> None:
    source = write_source(
        tmp_path,
        "2019-Oct.csv",
        [
            row("00:00:01", price="0.00"),
            row("00:00:02", price="-1.50"),
            row("00:00:03", price="2.00"),
            row("00:00:03", price="2.00"),
            row("00:00:03", price="2.00"),
        ],
    )

    profile = profile_source_files([source])

    assert profile.counts.rows_priced_at_or_below_zero == 2
    # Two rows repeat an earlier one exactly.
    assert profile.counts.exact_duplicate_rows == 2


def test_distinct_shoppers_and_source_sessions_are_counted(tmp_path: Path) -> None:
    source = write_source(
        tmp_path,
        "2019-Oct.csv",
        [
            row("00:00:01", user_id="1", user_session="a"),
            row("00:00:02", user_id="1", user_session="b"),
            row("00:00:03", user_id="2", user_session="c"),
            row("00:00:04", user_id="2", user_session=""),
        ],
    )

    profile = profile_source_files([source])

    assert (profile.counts.shoppers, profile.counts.source_sessions) == (2, 3)


def test_purchases_with_no_earlier_cart_add_in_their_source_session_are_counted(
    tmp_path: Path,
) -> None:
    source = write_source(
        tmp_path,
        "2019-Oct.csv",
        [
            # Session a: Cart add then Purchase, fine.
            row("00:00:01", "cart", user_session="a"),
            row("00:00:02", "purchase", user_session="a"),
            # Session b: Purchase, then a Cart add after it.
            row("00:00:03", "purchase", user_session="b"),
            row("00:00:04", "cart", user_session="b"),
            # Session c: a Cart add in another session does not count.
            row("00:00:05", "purchase", user_session="c"),
            # No source session at all: not counted here, the empty user_session is its own issue.
            row("00:00:06", "purchase", user_session=""),
        ],
    )

    profile = profile_source_files([source])

    assert profile.counts.purchases_without_earlier_cart_add == 2


def silver_issues(markdown: str) -> list[str]:
    """The bullets of the profile's "Issues silver must handle" section."""
    section = markdown.split("## Issues silver must handle", 1)[1].split("\n## ", 1)[0]
    return [line for line in section.splitlines() if line.startswith("- ")]


def test_a_clean_source_has_no_issues_for_silver(tmp_path: Path) -> None:
    source = write_source(
        tmp_path,
        "2019-Oct.csv",
        [
            row("00:00:01", "cart", category_code="makeup", user_session="a"),
            row("00:00:02", "purchase", category_code="makeup", user_session="a"),
        ],
    )

    markdown = render_profile(profile_source_files([source]))

    assert silver_issues(markdown) == ["- None found."]


def test_each_problem_found_is_listed_as_an_issue_for_silver(tmp_path: Path) -> None:
    source = write_source(
        tmp_path,
        "2019-Oct.csv",
        [
            row("00:00:02", category_code="makeup"),
            row("00:00:01", price="0", category_code="makeup", user_session=""),
            row("00:00:01", price="0", category_code="makeup", user_session=""),
            row("00:00:03", "purchase", brand="", category_code="makeup", user_session="b"),
            row("00:00:04", "click", category_code="makeup"),
        ],
    )

    issues = silver_issues(render_profile(profile_source_files([source])))

    assert len(issues) == 7, issues
    for expected in [
        "1 row fails the event schema",
        "2019-Oct.csv is not in event-time order",
        "2 rows are priced at or below 0",
        "1 row repeats an earlier row exactly",
        "`brand` is empty in 1 row (20.0%)",
        "`user_session` is empty in 2 rows (40.0%)",
        "1 Purchase has no Cart add",
    ]:
        assert any(issue.startswith(f"- {expected}") for issue in issues), expected


def test_invalid_rows_are_all_counted_but_only_the_first_few_kept(tmp_path: Path) -> None:
    source = write_source(tmp_path, "2019-Oct.csv", [row("00:00:01", "click")] * 25)

    profile = profile_source_files([source])

    assert profile.invalid_row_count == 25
    assert [bad.record_number for bad in profile.invalid_rows] == list(range(1, 21))


def test_a_column_rarely_empty_shows_its_count_rather_than_a_rounded_0_percent(
    tmp_path: Path,
) -> None:
    rows = [row(f"{n // 3600:02d}:{n // 60 % 60:02d}:{n % 60:02d}") for n in range(3000)]
    rows[0] = row("00:00:00", brand="")
    source = write_source(tmp_path, "2019-Oct.csv", rows)

    issues = silver_issues(render_profile(profile_source_files([source])))

    assert any(issue.startswith("- `brand` is empty in 1 row (<0.1%)") for issue in issues)


def test_rows_that_fail_the_schema_do_not_count_towards_the_time_range_or_order(
    tmp_path: Path,
) -> None:
    bad_time = row("00:00:00")
    bad_time[0] = ""
    source = write_source(tmp_path, "2019-Oct.csv", [row("00:00:01"), bad_time, row("00:00:02")])

    (file,) = profile_source_files([source]).files

    assert (file.rows, file.first_event_time, file.sorted_by_event_time) == (
        3,
        "2019-10-01 00:00:01 UTC",
        True,
    )
