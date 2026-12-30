output "service_account_email" {
  description = "Least-privilege Service Account email assigned to TripLedger."
  value       = google_service_account.agent_sa.email
}

output "cloud_run_service_url" {
  description = "HTTPS endpoint of the deployed TripLedger Cloud Run v2 service."
  value       = google_cloud_run_v2_service.tripledger_api.uri
}

output "artifact_registry_repository" {
  description = "Artifact Registry path for TripLedger container builds."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent_repo.repository_id}"
}

output "staging_bucket_uri" {
  description = "GCS staging bucket URI for `adk deploy agent_engine`."
  value       = "gs://${google_storage_bucket.agent_staging.name}"
}

output "vertex_search_data_store_id" {
  description = "Discovery Engine / Vertex AI Search data store ID."
  value       = google_discovery_engine_data_store.travel_guides.data_store_id
}

output "secret_manager_ids" {
  description = "Secret Manager resource IDs injected at runtime."
  value = {
    google_api_key = google_secret_manager_secret.google_api_key.secret_id
    session_db_url = google_secret_manager_secret.session_db_url.secret_id
  }
}
