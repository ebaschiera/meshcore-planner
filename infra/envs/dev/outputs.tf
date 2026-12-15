output "data_buckets" {
  description = "Buckets mounted by the planner job."
  value       = module.planner.data_buckets
}

output "run_job" {
  description = "Command that runs a queued calculation (replace ID) and waits for it."
  value       = module.planner.run_job
}

output "web_url" {
  description = "Address of the dev web app."
  value       = module.planner.web_url
}
