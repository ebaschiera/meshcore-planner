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
  value       = module.planner.data_buckets
}

output "run_job" {
  description = "Command that runs a queued calculation (replace ID) and waits for it."
  value       = module.planner.run_job
}

output "web_url" {
  description = "Address of the web app."
  value       = module.planner.web_url
}

output "upload_service_account" {
  description = "Identity the home server borrows to copy the monthly map data and the bot extract."
  value       = module.planner.upload_service_account
}

output "github_workload_identity_provider" {
  description = "Value of workload_identity_provider in the workflows."
  value       = google_iam_workload_identity_pool_provider.actions.name
}

output "github_service_accounts" {
  description = "Identities the workflows borrow."
  value = {
    plan  = google_service_account.ci_plan.email
    image = google_service_account.ci_image.email
  }
}

