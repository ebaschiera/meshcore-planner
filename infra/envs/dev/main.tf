# Development: a project of its own, so that a mistake here cannot reach prod. The same modules as prod;
# what differs is in the values, and in what dev borrows from prod: the bucket of the state and the images.

module "project" {
  source = "../../modules/project"

  project_id      = var.project_id
  billing_account = var.billing_account
  budget_amount   = var.budget_amount
}

module "planner" {
  source = "../../modules/planner"

  project_id     = module.project.project_id
  project_number = module.project.number
  region         = var.region

  # From the registry of prod: the image tried here is the very one that goes to prod afterwards
  # Who may enter besides the invited, and how many calculations a day for everybody (tappa 6)
  open_to_all_google_accounts = var.open_to_all_google_accounts
  max_total_per_day           = var.max_total_per_day

  image = "${local.registry}/mcplan@${var.image_digest}"

  invited_users   = var.invited_users
  keep_days       = var.keep_days
  privacy_contact = var.privacy_contact
  schedule_paused = true

  # The data are copied before a test and deleted after: kept 7 more days, they would be paid for
  soft_delete_days = 0

  # Nobody copies data from home to dev and nobody gets an email: data_uploaders and alert_email stay empty

  # The job and the service cannot start before Cloud Run may read the image. Here a depends_on on the
  # whole module is harmless: the planner module has no data sources, which it would make wait for the apply
  depends_on = [google_artifact_registry_repository_iam_member.pull]
}
