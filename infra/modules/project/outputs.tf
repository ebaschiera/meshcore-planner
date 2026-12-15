# The ID that was passed in, given back only once the APIs are enabled. Whoever builds on this project
# reads it from here instead of from its own variable: every resource that names it then waits for the
# APIs by itself, without a depends_on on the whole module
output "project_id" {
  description = "ID of the project, available once its APIs are enabled."
  value       = var.project_id
  depends_on  = [google_project_service.enabled]
}

output "number" {
  description = "Number of the project, used in the names of the accounts Google creates for its services."
  value       = data.google_project.this.number
}
