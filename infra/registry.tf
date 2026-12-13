# Docker images of the planner
resource "google_artifact_registry_repository" "images" {
  repository_id = "mcplan"
  description   = "MeshCore planner images"
  format        = "DOCKER"
  location      = var.region # same region as Cloud Run: faster start, no transfer cost

  # Delete what is older than 30 days, but always keep the 3 most recent versions: KEEP wins over
  # DELETE, and on its own deletes nothing
  cleanup_policy_dry_run = false

  cleanup_policies {
    id     = "delete-old"
    action = "DELETE"
    condition {
      tag_state  = "ANY"
      older_than = "2592000s" # 30 days
    }
  }

  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 3
    }
  }

  depends_on = [google_project_service.enabled]
}
