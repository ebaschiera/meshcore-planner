# Cloud Run reads the image with an account that Google creates in every project when the API is enabled
# (the "service agent"), not with the identities of the job and of the service. That of dev may read the
# registry of prod, and nothing else in prod.
#
# The grant is on a resource of prod but is written here: it exists for dev, and goes away with it.
# Whoever applies dev therefore needs to be allowed to change the permissions of that registry.
resource "google_artifact_registry_repository_iam_member" "pull" {
  project    = var.registry_project
  location   = var.region
  repository = var.registry_repository
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:service-${module.project.number}@serverless-robot-prod.iam.gserviceaccount.com"

  # The service agent exists only once the Cloud Run API is enabled
  depends_on = [module.project]
}

locals {
  registry = "${var.region}-docker.pkg.dev/${var.registry_project}/${var.registry_repository}"
}
