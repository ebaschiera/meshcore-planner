output "image_repository" {
  description = "Prefix of the image names to push."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "state_bucket" {
  description = "Bucket for the gcs backend block."
  value       = google_storage_bucket.tfstate.name
}
