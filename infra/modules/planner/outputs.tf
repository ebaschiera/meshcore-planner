output "data_buckets" {
  description = "Buckets mounted by the planner job."
  value       = { for name, bucket in google_storage_bucket.data : name => bucket.name }
}

output "run_job" {
  description = "Command that runs a queued calculation (replace ID) and waits for it."
  value       = "gcloud run jobs execute ${google_cloud_run_v2_job.planner.name} --project ${var.project_id} --region ${var.region} --args ID --wait"
}

output "web_url" {
  description = "Address of the web app."
  value       = google_cloud_run_v2_service.web.uri
}

output "upload_service_account" {
  description = "Identity the home server borrows to copy the monthly map data and the bot extract."
  value       = google_service_account.uploader.email
}
