# GitHub Actions without keys (Workload Identity Federation). At every run GitHub gives the workflow a
# token signed by GitHub, which says which repository, branch and event it comes from. Google checks the
# signature, and in exchange gives a token of one of the two identities below, valid for one hour. No key
# is stored anywhere: there is nothing to steal from the secrets of the repository.
#
# - mcplan-ci-plan: runs `terraform plan` of prod and dev on every pull request. Reads, never changes.
# - mcplan-ci-image: builds the image and pushes it to the registry, only from the main branch.
#
# The apply stays by hand: on a private repository of the free plan GitHub environments have no manual
# approval, so nothing would stop an apply of prod.

locals {
  pool_principals = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}"
}

# The pool holds the external identities; the provider says whom it trusts and how to read its tokens.
# Deleted, both stay for 30 days and their IDs cannot be used again meanwhile
resource "google_iam_workload_identity_pool" "github" {
  project                   = module.project.project_id
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
}

resource "google_iam_workload_identity_pool_provider" "actions" {
  project                            = module.project.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "actions"
  display_name                       = "GitHub Actions"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  # Which claims of the GitHub token become attributes, to be named in the grants below
  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }

  # Any repository on GitHub can ask for a token for this provider: only this one gets it. By number, not
  # by name: a name can be taken by somebody else after a rename or a deletion
  attribute_condition = "assertion.repository_id == \"${var.github_repository_id}\" && assertion.repository_owner_id == \"${var.github_owner_id}\""
}

# --- plan ---

resource "google_service_account" "ci_plan" {
  project      = module.project.project_id
  account_id   = "mcplan-ci-plan"
  display_name = "GitHub Actions: terraform plan"
}

# Every run of this repository, from any branch or pull request, may borrow it: it only reads
resource "google_service_account_iam_member" "ci_plan" {
  service_account_id = google_service_account.ci_plan.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "${local.pool_principals}/attribute.repository/${var.github_repository}"
}

module "plan_reader" {
  source = "../../modules/plan_reader"

  project_id = module.project.project_id
  member     = google_service_account.ci_plan.member
  objects = {
    reports_folder = { bucket = module.planner.data_buckets["jobs"], name = "out/" }
  }
}

# The states of prod and dev. A plan with -lock=false only reads them
resource "google_storage_bucket_iam_member" "ci_plan_state" {
  bucket = google_storage_bucket.tfstate.name
  role   = "roles/storage.objectViewer"
  member = google_service_account.ci_plan.member
}

# The budgets are on the billing account, not in a project, and no role reads only them: Billing Account
# Viewer also shows the costs of the other projects of the account
resource "google_billing_account_iam_member" "ci_plan" {
  billing_account_id = var.billing_account
  role               = "roles/billing.viewer"
  member             = google_service_account.ci_plan.member
}

# The values of terraform.tfvars, which the plan needs. In Secret Manager and not among the secrets of
# GitHub: they hold the addresses of the invited people, which then stay with Google, as in the state.
# Terraform creates the secrets empty; the values are added by hand (infra/push_tfvars.sh), so they do
# not pass through the code
resource "google_secret_manager_secret" "tfvars" {
  for_each = toset(["prod", "dev"])

  project   = module.project.project_id
  secret_id = "tfvars-${each.key}"

  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }
}

resource "google_secret_manager_secret_iam_member" "ci_plan" {
  for_each = google_secret_manager_secret.tfvars

  project   = each.value.project
  secret_id = each.value.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.ci_plan.member
}

# --- image ---

resource "google_service_account" "ci_image" {
  project      = module.project.project_id
  account_id   = "mcplan-ci-image"
  display_name = "GitHub Actions: planner image"
}

# Only runs on main: a pull request, even of this repository, cannot push an image
resource "google_service_account_iam_member" "ci_image" {
  service_account_id = google_service_account.ci_image.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "${local.pool_principals}/attribute.ref/refs/heads/main"
}

resource "google_artifact_registry_repository_iam_member" "ci_image" {
  project    = google_artifact_registry_repository.images.project
  location   = google_artifact_registry_repository.images.location
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.writer"
  member     = google_service_account.ci_image.member
}
