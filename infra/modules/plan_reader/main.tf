# What `terraform plan` needs to read in one project, and nothing more. GitHub Actions runs the plan of
# every pull request with this role (envs/prod/github.tf).
#
# Not the predefined Viewer role: on every bucket Google gives the viewers of the project the right to
# read all the objects (legacyObjectReader for projectViewer), and the jobs bucket holds the calculations
# of the users. Here only the metadata of the resources, their permissions, and one object by name.

locals {
  # One line per kind of resource the configurations hold. A plan that fails with "Permission denied"
  # names the missing permission: it goes here
  permissions = [
    "resourcemanager.projects.get",          # data.google_project
    "resourcemanager.projects.getIamPolicy", # google_project_iam_member
    "serviceusage.services.get",
    "serviceusage.services.list",
    "serviceusage.services.use", # calls charged to the project (user_project_override in providers.tf)
    "storage.buckets.get",
    "storage.buckets.getIamPolicy",
    "artifactregistry.repositories.get",
    "artifactregistry.repositories.getIamPolicy",
    "iam.roles.get",
    "iam.serviceAccounts.get",
    "iam.serviceAccounts.getIamPolicy",
    "iam.workloadIdentityPools.get",
    "iam.workloadIdentityPools.getAttestationRules", # read by the provider together with the pool
    "iam.workloadIdentityPoolProviders.get",
    "run.jobs.get",
    "run.jobs.getIamPolicy",
    "run.services.get",
    "run.services.getIamPolicy",
    "iap.web.getIamPolicy",
    "iap.webServices.getIamPolicy",
    "iap.webServiceVersions.getIamPolicy",
    "cloudscheduler.jobs.get",
    "monitoring.alertPolicies.get",
    "monitoring.notificationChannels.get",
    "secretmanager.secrets.get",
    "secretmanager.secrets.getIamPolicy",
  ]
}

# A custom role belongs to a project: one per project. Deleted, its ID stays taken for 37 days
resource "google_project_iam_custom_role" "plan" {
  project     = var.project_id
  role_id     = "mcplanTerraformPlan"
  title       = "Terraform plan of the planner"
  description = "Read the resources and their permissions, never the data"
  permissions = local.permissions
}

resource "google_project_iam_member" "plan" {
  project = var.project_id
  role    = google_project_iam_custom_role.plan.name
  member  = var.member
}

# Objects that Terraform itself creates, and so reads back at every plan. One by one, with a condition on
# the name: the grant is on the bucket, but only that object can be read
resource "google_storage_bucket_iam_member" "objects" {
  for_each = var.objects

  bucket = each.value.bucket
  role   = "roles/storage.objectViewer"
  member = var.member

  condition {
    title      = "only_${each.key}"
    expression = "resource.name == \"projects/_/buckets/${each.value.bucket}/objects/${each.value.name}\""
  }
}
