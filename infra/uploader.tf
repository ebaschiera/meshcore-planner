# Who copies data from the home server: the monthly map data to the cache bucket, the bot data every day.
#
# A service account without a key: the people in data_uploaders log in with their own Google account and
# borrow this identity for an hour at a time ("impersonation"). The scripts can then write only where they
# need to, whatever else that person may do in the project, and there is no key file to lose.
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

# Once a day the same identity sends the extract of the bot database, which the job reads from the other
# bucket. That one also holds the calculations of the users, so the grant has a condition: only the
# objects whose name starts with "bot/". Conditions need uniform_bucket_level_access on the bucket
resource "google_storage_bucket_iam_member" "uploader_bot" {
  bucket = google_storage_bucket.data["jobs"].name
  role   = "roles/storage.objectUser"
  member = google_service_account.uploader.member

  condition {
    title       = "only_bot_folder"
    description = "The extract of the bot database, not the calculations"
    expression  = "resource.name.startsWith(\"projects/_/buckets/${google_storage_bucket.data["jobs"].name}/objects/bot/\")"
  }
}
