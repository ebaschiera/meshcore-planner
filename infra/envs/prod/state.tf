# Bucket of the Terraform state itself, of every environment (one prefix each). Created with a local state,
# which is then moved here.
resource "google_storage_bucket" "tfstate" {
  project  = module.project.project_id
  name     = "${var.project_id}-tfstate" # unique across all of Google Cloud
  location = var.region

  # Permissions only through IAM, and no way to make an object public by mistake
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  # Every write keeps the previous state, to go back after a damaged one
  versioning {
    enabled = true
  }

  # A rule of the bucket: delete a replaced version once 10 newer ones exist
  lifecycle_rule {
    condition {
      num_newer_versions = 10
      with_state         = "ARCHIVED"
    }
    action {
      type = "Delete"
    }
  }

  # An instruction to Terraform: refuse any plan that would destroy the bucket
  lifecycle {
    prevent_destroy = true
  }
}
