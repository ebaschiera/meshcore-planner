# Google APIs the project uses. serviceusage and cloudresourcemanager are enabled by hand: Terraform
# needs them to enable the others.
resource "google_project_service" "enabled" {
  for_each = var.services

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false # something outside Terraform may rely on them
}
