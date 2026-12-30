variable "project_id" {
  description = "Target Google Cloud project ID for synthetic TripLedger resources."
  type        = string
}

variable "region" {
  description = "Google Cloud region for Cloud Run, Artifact Registry, and Vertex AI."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Deployment environment label (dev, staging, prod)."
  type        = string
  default     = "dev"
}

variable "service_name" {
  description = "Base name for TripLedger Cloud Run and Vertex AI resources."
  type        = string
  default     = "tripledger-travel-agent"
}

variable "container_image" {
  description = "Container image URI built and pushed to Artifact Registry for Cloud Run."
  type        = string
  default     = "us-central1-docker.pkg.dev/example-project/tripledger/travel-budget-planner:latest"
}

variable "enable_agent_engine" {
  description = "Set true to provision a Vertex AI Agent Engine resource once staging package exists."
  type        = bool
  default     = false
}

variable "agent_engine_package_uri" {
  description = "GCS URI of the packaged ADK wheel/tarball for Vertex AI Agent Engine."
  type        = string
  default     = ""
}
