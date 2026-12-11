# shopper-behaviour-pipeline

Real-time behavioural analytics on a replayed e-commerce clickstream: each shopping session is classified while it is still open, and the same events are processed in batch for comparison.

> **Work in progress.** The pipeline is being built ticket by ticket; most directories below are still empty.

## Layout

| Directory | What it holds |
| --- | --- |
| `replayer/` | Replays the historical event files into Kafka in event-time order, with optional fault injection |
| `backfill/` | Loads the full event history into the bronze layer in BigQuery |
| `beam/` | The Apache Beam streaming job: sessions, live classification and signals |
| `dbt/` | dbt models for the silver and gold layers (batch) |
| `infra/terraform/` | GCP infrastructure |
| `docker/` | Docker Compose stack for local Kafka, Connect, Prometheus and Grafana |
| `classification/` | Session features and the shopper-type rules, in pure Python for Beam |
| `config/` | Shared pipeline settings read by both dbt and Beam |
| `schemas/` | The event schema shared by every component |
| `grafana/` | Provisioned data sources and dashboards |
| `scripts/` | One-off and helper scripts |
| `tests/` | The pytest suite |

## Development

Requires [uv](https://docs.astral.sh/uv/) and `make`.

```sh
uv sync          # installs the pinned Python and the dev tools
make lint test
```

Each component has its own dependency group, installed only when needed (for example `uv sync --group replayer`). `make help` lists every target.

The source data is the [eCommerce Events History in Cosmetics Shop](https://www.kaggle.com/datasets/mkechinov/ecommerce-events-history-in-cosmetics-shop) dataset from Kaggle: about 20M events, Oct 2019 to Feb 2020, one CSV file per month. It is never committed. Downloading it needs a Kaggle API token (kaggle.com → Settings → API → Create New Token, saved as `~/.kaggle/access_token`, or `~/.kaggle/kaggle.json` for an older token, readable only by you).

```sh
make data       # downloads the monthly CSV files into data/raw/ (about 2.4 GB unzipped)
make profile    # checks every row against the event schema and rewrites docs/data-profile.md
```

[docs/data-profile.md](docs/data-profile.md) shows what the data holds and lists the data-quality issues silver has to handle.

Local services run in Docker (Docker Desktop or Docker Engine with Compose v2):

```sh
make up                 # Kafka on localhost:9092, with the events (6 partitions) and events-dlq topics
                        # and Prometheus on localhost:9090, scraping the Kafka exporter
make test-integration   # tests against the running services
make down               # stop; topics and their records are kept (make clean deletes them)
```

With Kafka up and the data downloaded, `make replay` replays 1 October 2019 into the `events` topic at 60× speed: an event-time hour takes a minute. Other ranges and speeds go in `REPLAY_ARGS`, e.g. `make replay REPLAY_ARGS='--from 2019-10-01T12:00 --to 2019-10-01T13:00 --fast'`; `--max-rate N` caps the events a second. It logs its throughput every 5 s, and Ctrl-C stops it after flushing the events already sent.

Prometheus keeps a day of metrics. Its config is in `docker/prometheus/`; after changing it, run `docker compose -f docker/compose.yaml restart prometheus`. Useful queries:

| Query | What it shows |
| --- | --- |
| `kafka_consumergroup_lag{topic="events"}` | How far each consumer group is behind, per partition |
| `kafka_topic_partition_current_offset{topic="events"}` | The latest offset of each partition |
| `topic:kafka_records_in:rate1m` | Records written per second to `events` and `events-dlq` |

GCP resources are managed with Terraform (version in `infra/terraform/versions.tf`) in `infra/terraform/`. After the one-off bootstrap (a project with billing, `gcloud auth application-default login`, and a versioned bucket for Terraform state), copy `terraform.tfvars.example` and `backend.hcl.example` there without the `.example` suffix and fill them in. Both copies are gitignored.

```sh
make tf-check     # formatting, validation and plan tests against a mocked provider; no credentials
make tf-plan      # what would change in GCP
make tf-apply     # enables the APIs; creates the data bucket, the budget, the service accounts,
                  # the bronze/silver/gold/live datasets and bronze.events
make tf-destroy   # removes them again; stops at bronze.events and anything still holding data
```

Each component (Kafka Connect, Grafana, Beam) runs as its own service account. `make keys` writes their key files to the gitignored `secrets/`, readable only by you, and leaves existing ones alone. To replace a key, revoke it first, since deleting the file alone leaves the old key valid: `gcloud iam service-accounts keys delete <private_key_id from the file> --iam-account=<client_email from the file>`, then delete the file and run `make keys`. Your own scripts use your `gcloud` login instead.

```console
$ make keys
...
created secrets/beam.json
created secrets/grafana.json
created secrets/kafka-connect.json
```

The history is backfilled from Avro files in the data bucket. `make backfill-prepare` converts each monthly CSV in `data/raw/` into `data/backfill/<month>.avro` (deflate-compressed, `ingest_path` backfill) and syncs them to `backfill/` in the data bucket, so both hold exactly the current months: a file whose CSV is gone is deleted, locally and in the bucket. Each event gets the same event ID as when it is replayed. A source record that is not a valid event stops the run, since the backfill must hold the whole history. `make backfill-load` then replaces the backfill rows in `bronze.events` with the files' events, in one transaction, and logs how many rows it deleted and loaded. It uses your application-default login.

### Example output

The shared pipeline config, as the JSON that dbt receives through `--vars`:

```console
$ make dbt-vars
{"session_gap_minutes": 30, "allowed_lateness_minutes": 60, "idle_cart_minutes": 15, "early_result_event_count": 5, "decisive_buyer_max_views": 5, "browser_min_views": 3, "deal_hunter_share_below_reference_price": 0.5}
```

An invalid event is rejected naming the bad field:

```console
$ uv run python -c "from schemas.event import validate_event; validate_event({'event_type': 'click'})"
...
schemas.event.InvalidEventError: invalid event: required field 'event_id' is missing
```

## Key design decisions

- **Deterministic event IDs.** The dataset has no event ID, so each event's ID is a hash of its source file's name and its CSV record number (`schemas/event_id.py`). Replay and backfill therefore give the same event the same ID, and duplicates can be dropped by it anywhere in the pipeline. The recipe is fixed: changing it would give every stored event a new ID.
- **One event schema.** `schemas/event.avsc` is the single definition of an event, used by the replayer, backfill, Pub/Sub, bronze and Beam. Events with a missing, mistyped or unknown field are rejected rather than loaded.
- **One config file for batch and streaming.** Session gap, allowed lateness and the shopper-type thresholds live only in `config/pipeline.yaml`. Beam loads it and dbt receives it as `--vars`, so the two paths cannot drift apart. A YAML file rather than a Python constants module, because dbt cannot import Python.
- **Budget in the billing account's currency.** The monthly budget is 10 units with alerts at 50%, 90% and 100%. The Budgets API rejects any currency other than the billing account's own, so Terraform leaves it unset rather than hard-coding dollars.
- **Destroy keeps APIs and data.** `make tf-destroy` leaves the APIs on, since turning one off can break things outside this config, and refuses to delete a data bucket that still holds files or a dataset that still holds tables. Terraform cannot delete `bronze.events` (deletion protection), so it is only ever deleted on purpose.
- **Service account keys never touch Terraform.** Terraform creates the accounts, but the keys are made by `make keys` with `gcloud`, so no private key is ever stored in Terraform state. Each account gets only the roles on the resources it uses, added by the change that creates each resource; BigQuery Job User is the one project-wide role, for Grafana and Beam, since BigQuery has nothing narrower.
- **One Python version of the shopper-type rules.** `classification/shopper_type.py` turns a session's events into features and checks the six rules in order; the Beam job will call it and the dbt models will mirror it in SQL. A stream can deliver events in any order and more than once, so it counts each event ID once and sorts by event time itself; events in the same second go in funnel order (View, Cart add, Cart removal, Purchase), then by event ID. Views before buying stop at the first Cart add or Purchase, whichever comes first. The Deal-hunter share counts each View with a price above 0 and a category reference price, so repeat views of one product count each time; a price of 0 or less is treated as missing. A property-based test checks the guarantees on random sessions and thresholds: a session with a Purchase is always a buyer or a Hesitator, and a Bounce is only a few Views.
- **A stable replay order.** The replayer streams the monthly files and merges them into one event-time order (`replayer/reader.py`); events at the same second go in order of file name, then CSV record, so every replay emits the same sequence. Records are numbered as `csv.reader` yields them, blank lines included, so event IDs match the backfill's (`schemas/source_row.py`). Memory stays flat however many events it reads. A file found out of order within the replayed range stops the replay rather than being merged wrongly. Each event goes to Kafka keyed by shopper, so a shopper's events stay in order on one partition, with an `event_ts` header (event time in epoch milliseconds) that Beam will use as the event's timestamp. The value is the same Avro-JSON Pub/Sub requires (ADR 0001), so Kafka Connect can forward it unchanged. Each event is due at the replay's start plus its event-time offset divided by the speed, so a slow send is caught up rather than delaying everything after it. The producer waits for all in-sync replicas and is idempotent, so a retried send is not written twice.
- **Bronze is the raw landing zone.** `bronze.events` holds every event as it arrived, from replay or backfill, in one table: the event schema's fields plus the Pub/Sub metadata columns, which are null for backfilled rows. Rows are only appended (the backfill may clear its own before a re-run); typing, cleaning and de-duplication happen in silver. It is partitioned by the day rows arrive and clustered by ingest path and shopper. `event_type` and `ingest_path` are stored as their position in the event schema's symbol list, because that is how a Pub/Sub BigQuery subscription writes Avro enums; silver turns them back into names (ADR 0002). The columns live in `infra/terraform/schemas/bronze_events.json`, and a test checks them against the event schema.
- **The backfill is replaced in one transaction.** `backfill/load.py` runs one BigQuery script: it deletes the rows with `ingest_path` backfill (the only delete bronze allows), then inserts every event from the Avro files through an external table defined for the job, mapping each enum name to its `event.avsc` position (an unknown name fails the run). A failed script therefore leaves the previous backfill in place, a re-run never doubles it, and stream rows are never touched. It is a query rather than a free load job, because a load job would store the enums as names (ADR 0002); a re-run bills about 4.3 GB (the delete bills the whole rows it removes), far inside the free 1 TB a month. The job is capped at 10 GiB billed, so a mistake fails instead of billing more.
- **Kafka in KRaft mode, topics created explicitly.** One local broker with no ZooKeeper. Automatic topic creation is off, so a misspelt topic name fails instead of silently creating a new topic.
- **Kafka metrics through an exporter.** A Kafka exporter turns topic offsets and consumer-group lag into Prometheus metrics, limited to `events` and `events-dlq`, so Kafka's internal topics add no noise. The record rate is a Prometheus recording rule over the offsets, so dashboards don't each repeat the query.

## Licence

MIT. See [LICENSE](LICENSE).
