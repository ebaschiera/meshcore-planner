output "image_repository" {
  description = "Prefix of the image names to push."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "state_bucket" {
  description = "Bucket for the gcs backend block."
  value       = google_storage_bucket.tfstate.name
}

output "data_buckets" {
  description = "Buckets mounted by the planner job."
  value       = { for name, bucket in google_storage_bucket.data : name => bucket.name }
}

output "run_job" {
  description = "Command that runs a queued calculation (replace ID) and waits for it."
  value       = "gcloud run jobs execute ${google_cloud_run_v2_job.planner.name} --region ${var.region} --args ID --wait"
}

output "web_url" {
  description = "Address of the web app."
  value       = google_cloud_run_v2_service.web.uri
}

output "upload_service_account" {
  description = "Identity the home server borrows to copy the monthly map data."
  value       = google_service_account.uploader.email
}
