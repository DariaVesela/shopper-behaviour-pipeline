# Source data profile

Written by `make profile` from the files in `data/raw/`; rerun it rather than editing this file.

## Files

| File | Rows | First event | Last event | In event-time order |
| --- | ---: | --- | --- | --- |
| 2019-Oct.csv | 4,102,283 | 2019-10-01 00:00:00 UTC | 2019-10-31 23:59:54 UTC | yes |
| 2019-Nov.csv | 4,635,837 | 2019-11-01 00:00:02 UTC | 2019-11-30 23:59:58 UTC | yes |
| 2019-Dec.csv | 3,533,286 | 2019-12-01 00:00:00 UTC | 2019-12-31 23:59:57 UTC | yes |
| 2020-Jan.csv | 4,264,752 | 2020-01-01 00:00:00 UTC | 2020-01-31 23:59:58 UTC | yes |
| 2020-Feb.csv | 4,156,682 | 2020-02-01 00:00:01 UTC | 2020-02-29 23:59:59 UTC | yes |
| **All files** | 20,692,840 | | | |

## Event types

| Event type | Rows | Share |
| --- | ---: | ---: |
| view | 9,657,821 | 46.7% |
| cart | 5,768,333 | 27.9% |
| remove_from_cart | 3,979,679 | 19.2% |
| purchase | 1,287,007 | 6.2% |

## Empty values

| Column | Rows empty | Share |
| --- | ---: | ---: |
| `event_time` | 0 | 0.0% |
| `event_type` | 0 | 0.0% |
| `product_id` | 0 | 0.0% |
| `category_id` | 0 | 0.0% |
| `category_code` | 20,339,246 | 98.3% |
| `brand` | 8,757,117 | 42.3% |
| `price` | 0 | 0.0% |
| `user_id` | 0 | 0.0% |
| `user_session` | 4,598 | <0.1% |

## Other counts

| Count | Value |
| --- | ---: |
| Distinct shoppers (`user_id`) | 1,639,358 |
| Distinct source sessions (`user_session`) | 4,535,941 |
| Rows priced at or below 0 | 104,288 |
| Rows that repeat an earlier row exactly | 1,109,098 |
| Purchases | 1,287,007 |
| Purchases with no Cart add at or before them in their source session | 261,999 |

## Event schema check

Every row is a valid event under `schemas/event.avsc`.

## Issues silver must handle

- 104,288 rows are priced at or below 0: treat the price as missing and leave it out of category reference prices, as the shopper-type rules already do.
- 1,109,098 rows repeat an earlier row exactly. Each has its own event ID (a different record number), so deduplicating by event ID keeps them: decide whether silver also drops repeats by content.
- `category_code` is empty in 20,339,246 rows (98.3%): silver must allow nulls there.
- `brand` is empty in 8,757,117 rows (42.3%): silver must allow nulls there.
- `user_session` is empty in 4,598 rows (<0.1%): silver must allow nulls there.
- 261,999 Purchases have no Cart add at or before them in their source session: views before buying stop at the first Cart add or Purchase, whichever comes first, as in the shopper-type rules.
