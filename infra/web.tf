# The web app, reachable only by invited people. For now it runs Google's sample page: first we check
# that the invitations work, then the planner takes its place.

# Its own identity, separate from the job's. With no permissions until the planner needs them
resource "google_service_account" "web" {
  account_id   = "mcplan-web"
  display_name = "MeshCore planner web app"

  depends_on = [google_project_service.enabled]
}

resource "google_cloud_run_v2_service" "web" {
  name     = "mcplan-web"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL" # reachable from the Internet, but IAP answers first

  # Identity-Aware Proxy: Google asks who the visitor is, and lets only invited people reach the app
  iap_enabled = true

  deletion_protection = false # holds no data

  template {
    service_account = google_service_account.web.email

    # Zero instances when nobody uses it (nothing to pay), never more than one
    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }

    containers {
      image = "us-docker.pkg.dev/cloudrun/container/hello"

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        # Pay for the CPU only while a request is being served. It is the default, but setting
        # "limits" turns it off unless it is written here
        cpu_idle = true
      }
    }
  }

  depends_on = [google_project_service.enabled]
}

# Only IAP may call the service: a request that avoids it gets a 403. The account is Google's; it is
# created by hand once (README, stage 3)
resource "google_cloud_run_v2_service_iam_member" "iap" {
  name     = google_cloud_run_v2_service.web.name
  location = google_cloud_run_v2_service.web.location
  role     = "roles/run.invoker"
  member   = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-iap.iam.gserviceaccount.com"
}

# The invitations: one grant per person. Removing an address from the list takes the access away
resource "google_iap_web_cloud_run_service_iam_member" "invited" {
  for_each = var.invited_users

  cloud_run_service_name = google_cloud_run_v2_service.web.name
  location               = google_cloud_run_v2_service.web.location
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = "user:${each.value}"
}
