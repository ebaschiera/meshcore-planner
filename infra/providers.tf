# Credentials are not here: the provider finds the ones of `gcloud auth application-default login`
provider "google" {
  project = var.project_id
  region  = var.region

  # With user credentials some APIs (budgets among them) answer 403 unless told which project the
  # calls are charged to
  user_project_override = true
  billing_project       = var.project_id

  # Added to every resource that supports labels, to tell costs apart in the billing reports
  default_labels = {
    app = "mcplan"
  }
}
