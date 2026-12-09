# Tests against a mocked Google provider: no credentials or network needed.

mock_provider "google" {
  source = "./tests/mocks"
}

variables {
  project_id      = "test-project"
  billing_account = "000000-000000-000000"
}

run "creates_the_four_layer_datasets_in_the_region" {
  command = plan

  assert {
    condition     = toset(keys(google_bigquery_dataset.layer)) == toset(["bronze", "silver", "gold", "live"])
    error_message = "There should be a bronze, silver, gold and live dataset."
  }
  assert {
    condition     = alltrue([for dataset in google_bigquery_dataset.layer : dataset.location == "us-central1"])
    error_message = "Every dataset should be in the pipeline's region."
  }
  assert {
    condition     = alltrue([for dataset in google_bigquery_dataset.layer : !dataset.delete_contents_on_destroy])
    error_message = "Destroy should refuse to delete a dataset that still holds tables."
  }
}

run "bronze_events_is_partitioned_by_ingestion_day_and_clustered" {
  command = plan

  assert {
    condition     = google_bigquery_table.bronze_events.dataset_id == "bronze"
    error_message = "events should be in the bronze dataset."
  }
  assert {
    # No partitioning field: BigQuery partitions by the day each row arrived.
    condition = (
      one(google_bigquery_table.bronze_events.time_partitioning).type == "DAY"
      && one(google_bigquery_table.bronze_events.time_partitioning).field == null
    )
    error_message = "bronze.events should be partitioned by ingestion day."
  }
  assert {
    condition     = google_bigquery_table.bronze_events.clustering == tolist(["ingest_path", "user_id"])
    error_message = "bronze.events should be clustered by ingest_path, then user_id."
  }
}

run "bronze_events_cannot_be_deleted_by_terraform" {
  command = plan

  assert {
    condition     = google_bigquery_table.bronze_events.deletion_protection
    error_message = "bronze.events should have deletion protection on."
  }
}

run "outputs_the_bronze_events_table_id" {
  command = plan

  assert {
    condition     = output.bronze_events_table == "test-project.bronze.events"
    error_message = "The bronze_events_table output should be project.bronze.events."
  }
}
