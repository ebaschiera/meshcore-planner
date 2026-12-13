# What the planner reads and writes. Two buckets, because the contents differ:
# - cache: terrain, land cover, sites... Public data, can be downloaded or uploaded again
# - jobs:  scenarios, bot data, analyzer history and reports. Holds private coordinates
resource "google_storage_bucket" "data" {
  for_each = toset(["cache", "jobs"])

  name     = "${var.project_id}-${each.key}"
  location = var.region # same region as the job: reads are faster and free of transfer charges

  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  # Unlike lifecycle.prevent_destroy this is saved in the state: it also works when the whole block
  # is deleted from the code. To really delete a bucket, first apply "DELETE" here
  deletion_policy = "PREVENT"

  depends_on = [google_project_service.enabled]
}

# A bucket has no real folders: without an object named "out/" the mounted folder would not exist,
# and the job could not write its report there
resource "google_storage_bucket_object" "reports_folder" {
  bucket  = google_storage_bucket.data["jobs"].name
  name    = "out/"
  content = " "
}
