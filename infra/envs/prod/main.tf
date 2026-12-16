# Production: the project that invited people use. The code is in the modules, shared with dev; here are
# only the values, and what exists once for all environments (state.tf, registry.tf)

module "project" {
  source = "../../modules/project"

  project_id      = var.project_id
  billing_account = var.billing_account
  budget_amount   = var.budget_amount
}

module "planner" {
  source = "../../modules/planner"

  # From the module, not from var.project_id: so every resource waits for the APIs
  project_id     = module.project.project_id
  project_number = module.project.number
  region         = var.region

  # Who may enter besides the invited, and how many calculations a day for everybody (tappa 6)
  open_to_all_google_accounts = var.open_to_all_google_accounts
  max_total_per_day           = var.max_total_per_day

  image = "${var.region}-docker.pkg.dev/${module.project.project_id}/${google_artifact_registry_repository.images.repository_id}/mcplan@${var.image_digest}"

  invited_users   = var.invited_users
  data_uploaders  = var.data_uploaders
  keep_days       = var.keep_days
  privacy_contact = var.privacy_contact
  alert_email     = var.alert_email
}
