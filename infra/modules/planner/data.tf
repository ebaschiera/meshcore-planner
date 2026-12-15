locals {
  # Deleted after keep_days. The rest of the two buckets stays: the job needs it
  expiring = {
    jobs = ["out/jobs/", "out/users/"]
    # sun and temperature of a point: the file name has its exact coordinates, and the arrival of a
    # calculation may be somebody's house. Downloaded again when needed
    cache = ["solar/"]
  }
}

# What the planner reads and writes. Two buckets, because the contents differ:
# - cache: terrain, land cover, sites... Public data, can be downloaded or uploaded again
# - jobs:  scenarios, bot data, analyzer history and reports. Holds private coordinates
resource "google_storage_bucket" "data" {
  for_each = toset(["cache", "jobs"])

  project  = var.project_id
  name     = "${var.project_id}-${each.key}"
  location = var.region # same region as the job: reads are faster and free of transfer charges

  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  # Unlike lifecycle.prevent_destroy this is saved in the state: it also works when the whole block
  # is deleted from the code. To really delete a bucket, first apply "DELETE" here
  deletion_policy = "PREVENT"

  # What tells about people goes away by itself. Google checks each object about once a day and counts from
  # when it was last written; a deleted object can be recovered for 7 more days (soft delete)
  # Absent: Google's default, 7 days. The days of soft delete are paid like the others
  dynamic "soft_delete_policy" {
    for_each = var.soft_delete_days == null ? [] : [var.soft_delete_days]
    content {
      retention_duration_seconds = soft_delete_policy.value * 86400
    }
  }

  lifecycle_rule {
    condition {
      age            = var.keep_days
      matches_prefix = local.expiring[each.key]
    }
    action {
      type = "Delete"
    }
  }
}

# A bucket has no real folders: without an object named "out/" the mounted folder would not exist,
# and the job could not write its report there
resource "google_storage_bucket_object" "reports_folder" {
  bucket  = google_storage_bucket.data["jobs"].name
  name    = "out/"
  content = " "
}
