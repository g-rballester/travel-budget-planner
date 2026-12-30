locals {
  required_apis = toset([
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudtrace.googleapis.com",
    "discoveryengine.googleapis.com",
    "dlp.googleapis.com",
    "logging.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
  ])

  agent_sa_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/discoveryengine.viewer",
    "roles/dlp.user",
    "roles/logging.logWriter",
    "roles/secretmanager.secretAccessor",
  ])
}

# 1. Enable required Google Cloud APIs declaratively
resource "google_project_service" "enabled_apis" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# 2. Dedicated least-privilege Service Account for the TripLedger Agent
resource "google_service_account" "agent_sa" {
  account_id   = "${var.service_name}-sa"
  display_name = "TripLedger Travel & Budget Planner Agent SA"
  description  = "Least-privilege runtime identity for TripLedger ADK services."
  depends_on   = [google_project_service.enabled_apis]
}

resource "google_project_iam_member" "agent_sa_bindings" {
  for_each = local.agent_sa_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.agent_sa.email}"
}

# 3. Secure Secret Manager containers (secret versions populated out-of-band / CI)
resource "google_secret_manager_secret" "google_api_key" {
  secret_id = "tripledger-google-api-key"

  replication {
    auto {}
  }

  labels = {
    app         = "tripledger"
    environment = var.environment
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret" "session_db_url" {
  secret_id = "tripledger-session-db-url"

  replication {
    auto {}
  }

  labels = {
    app         = "tripledger"
    environment = var.environment
  }

  depends_on = [google_project_service.enabled_apis]
}

# 4. Artifact Registry repository for Cloud Run container images
resource "google_artifact_registry_repository" "agent_repo" {
  location      = var.region
  repository_id = "tripledger"
  description   = "Container images for TripLedger Travel & Budget Planner"
  format        = "DOCKER"

  depends_on = [google_project_service.enabled_apis]
}

# 5. GCS Staging Bucket for Vertex AI Agent Engine (`adk deploy agent_engine`)
resource "google_storage_bucket" "agent_staging" {
  name                        = "${var.project_id}-${var.service_name}-staging"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true

  versioning {
    enabled = true
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_storage_bucket_iam_member" "agent_staging_access" {
  bucket = google_storage_bucket.agent_staging.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.agent_sa.email}"
}

# 6. Vertex AI Search (Discovery Engine) Data Store for persistent destination guides
resource "google_discovery_engine_data_store" "travel_guides" {
  location                    = "global"
  data_store_id               = "tripledger-travel-guides-${var.environment}"
  display_name                = "TripLedger Synthetic Travel Guides (${var.environment})"
  industry_vertical           = "GENERIC"
  content_config              = "CONTENT_REQUIRED"
  solution_types              = ["SOLUTION_TYPE_SEARCH"]
  create_advanced_site_search = false

  depends_on = [google_project_service.enabled_apis]
}

# 7. Cloud Run v2 Service with Secret Manager injection (zero hardcoded keys)
resource "google_cloud_run_v2_service" "tripledger_api" {
  name     = "${var.service_name}-${var.environment}"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.agent_sa.email

    scaling {
      min_instance_count = 0
      max_instance_count = 5
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      env {
        name  = "TRIPLEDGER_ENV"
        value = var.environment
      }
      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "GCP_LOCATION"
        value = var.region
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "ENABLE_CLOUD_DLP"
        value = "true"
      }
      env {
        name  = "ENABLE_CLOUD_TRACE"
        value = "true"
      }
      env {
        name  = "VERTEX_SEARCH_DATA_STORE_ID"
        value = google_discovery_engine_data_store.travel_guides.data_store_id
      }
      env {
        name = "GOOGLE_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.google_api_key.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "SESSION_DB_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.session_db_url.secret_id
            version = "latest"
          }
        }
      }

      resources {
        limits = {
          cpu    = "2"
          memory = "1Gi"
        }
      }
    }
  }

  depends_on = [
    google_project_service.enabled_apis,
    google_project_iam_member.agent_sa_bindings,
  ]
}

# 8. Optional Vertex AI Agent Engine (Reasoning Engine) resource
resource "google_vertex_ai_reasoning_engine" "tripledger_engine" {
  provider     = google-beta
  count        = var.enable_agent_engine ? 1 : 0
  display_name = "${var.service_name}-${var.environment}"
  description  = "TripLedger synthetic multi-agent Travel & Budget Planner on Vertex AI Agent Engine"
  region       = var.region

  spec {
    service_account = google_service_account.agent_sa.email
    agent_framework = "google-adk"

    package_spec {
      dependency_files_gcs_uri = var.agent_engine_package_uri
      python_version           = "3.12"
    }
  }

  depends_on = [
    google_project_service.enabled_apis,
    google_storage_bucket_iam_member.agent_staging_access,
  ]
}
