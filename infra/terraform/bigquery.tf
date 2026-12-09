# One dataset per layer of the pipeline.
resource "google_bigquery_dataset" "layer" {
  for_each = {
    bronze = "Raw events exactly as they arrived, from replay or backfill. Append-only."
    silver = "Typed, deduplicated events, sessions and category reference prices (dbt)."
    gold   = "Session features, shopper types and comparisons (dbt)."
    live   = "Open sessions and their provisional shopper types, written by the Beam job."
  }

  dataset_id  = each.key
  description = each.value
  location    = var.region

  # Destroy fails while a dataset still holds tables, so no layer is wiped by accident.
  delete_contents_on_destroy = false

  depends_on = [google_project_service.api]
}

# The landing zone, written by the Pub/Sub BigQuery subscription and the backfill. Its rules
# (append-only, enum columns as symbol positions) are in the README and ADR 0002.
resource "google_bigquery_table" "bronze_events" {
  dataset_id  = google_bigquery_dataset.layer["bronze"].dataset_id
  table_id    = "events"
  description = "Every event as it arrived. Columns: the event schema plus Pub/Sub metadata."

  schema = file("${path.module}/schemas/bronze_events.json")

  # No partitioning field: each row lands in the partition of the day it arrived.
  time_partitioning {
    type = "DAY"
  }
  clustering = ["ingest_path", "user_id"]

  deletion_protection = true
}

output "bronze_events_table" {
  description = "bronze.events as project.dataset.table, e.g. for make backfill-load."
  value       = "${var.project_id}.${google_bigquery_table.bronze_events.dataset_id}.${google_bigquery_table.bronze_events.table_id}"
}
