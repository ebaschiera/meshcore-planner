# Who copies the monthly map data from the home server to the cache bucket.
#
# A service account without a key: the people in data_uploaders log in with their own Google account and
# borrow this identity for an hour at a time ("impersonation"). The script can then write to the cache
# bucket only, whatever else that person may do in the project, and there is no key file to lose.
resource "google_service_account" "uploader" {
  account_id   = "mcplan-upload"
  display_name = "MeshCore planner data upload"

  depends_on = [google_project_service.enabled]
}

# Replacing an object needs the permission to delete it: objectCreator alone could only add new ones
resource "google_storage_bucket_iam_member" "uploader" {
  bucket = google_storage_bucket.data["cache"].name
  role   = "roles/storage.objectUser"
  member = google_service_account.uploader.member
}

# This grant is on the service account itself, not on the project: it allows to borrow this identity and
# no other. The project owner needs it too, the owner role does not include it
resource "google_service_account_iam_member" "uploader" {
  for_each = var.data_uploaders

  service_account_id = google_service_account.uploader.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "user:${each.value}"
}
