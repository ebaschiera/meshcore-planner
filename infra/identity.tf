# The identity of the job. Without one Cloud Run uses the project's default service account, which may
# have far wider permissions
resource "google_service_account" "planner" {
  account_id   = "mcplan-job"
  display_name = "MeshCore planner job"

  depends_on = [google_project_service.enabled]
}

# Read and write objects in the two data buckets, and nothing else: no access to the state bucket, no
# permission to change or delete the buckets.
# "member" adds this one grant; "binding" and "policy" would replace those made by others
resource "google_storage_bucket_iam_member" "planner" {
  for_each = google_storage_bucket.data # one grant per bucket

  bucket = each.value.name
  role   = "roles/storage.objectUser"
  member = google_service_account.planner.member
}
