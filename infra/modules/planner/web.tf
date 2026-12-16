# The web app, reachable only by invited people, or by every Google account (open_to_all_google_accounts). It shows the pages and starts the job of job.tf for each
# calculation: the planner never runs here.

locals {
  web_name       = "mcplan-web"
  web_port       = 8099 # as in the Dockerfile
  planner_job_id = "projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.planner.name}"

  # Who the identity token of IAP is made for. The app refuses tokens made for any other service.
  # Written out, not read from the service: a resource cannot refer to itself
  iap_audience = "/projects/${var.project_number}/locations/${var.region}/services/${local.web_name}"

  # The job writes the state of a calculation and the web app reads it: without this option it could see
  # a copy one minute old. Not needed for the cache, where nothing is followed live
  web_mount_options = {
    cache = local.mount_options
    jobs  = concat(local.mount_options, ["metadata-cache-ttl-secs=0"])
  }
}

# Its own identity, separate from the job's
resource "google_service_account" "web" {
  project      = var.project_id
  account_id   = "mcplan-web"
  display_name = "MeshCore planner web app"
}

# First permission: read and write the files of the calculations, and the repeater map in the cache,
# which the app refreshes once a day
resource "google_storage_bucket_iam_member" "web" {
  for_each = google_storage_bucket.data

  bucket = each.value.name
  role   = "roles/storage.objectUser"
  member = google_service_account.web.member
}

# Second permission, on this job only: start it choosing the calculation ("with overrides": the argument
# is different every time) and read how an execution ended
resource "google_cloud_run_v2_job_iam_member" "web" {
  for_each = toset(["roles/run.jobsExecutorWithOverrides", "roles/run.viewer"])

  project  = var.project_id
  name     = google_cloud_run_v2_job.planner.name
  location = google_cloud_run_v2_job.planner.location
  role     = each.value
  member   = google_service_account.web.member
}

resource "google_cloud_run_v2_service" "web" {
  project  = var.project_id
  name     = local.web_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL" # reachable from the Internet, but IAP answers first

  # Identity-Aware Proxy: Google asks who the visitor is, and lets only those allowed reach the app
  iap_enabled = true

  deletion_protection = false # holds no data

  template {
    service_account       = google_service_account.web.email
    execution_environment = "EXECUTION_ENVIRONMENT_GEN2" # full Linux: needed to mount the buckets

    # Zero instances when nobody uses it (nothing to pay), never more than one: the limits on the
    # calculations are checked inside one process
    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }

    containers {
      # The same image as the job. Here the CMD of the Dockerfile stays: it starts the web app
      image = google_cloud_run_v2_job.planner.template[0].template[0].containers[0].image

      ports {
        container_port = local.web_port
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi" # 0.4 GB while it reads the repeater map, plus the mounted buckets
        }
        # Pay for the CPU only while a request is being served. It is the default, but setting
        # "limits" turns it off unless it is written here
        cpu_idle = true
      }

      # Without one of the first two the app refuses to start on Cloud Run
      dynamic "env" {
        for_each = {
          MCPLAN_IAP_AUDIENCE = local.iap_audience
          MCPLAN_CLOUD_JOB    = local.planner_job_id
          MCPLAN_OUT          = "${local.jobs_dir}/out" # the same folder as the job
          MCPLAN_CONTACT      = var.privacy_contact
          MCPLAN_KEEP_DAYS    = var.keep_days # the same number as the rule of the bucket
          # the cap of the whole service; the privacy notice says who may enter
          MCPLAN_MAX_TOTAL_PER_DAY = var.max_total_per_day
          MCPLAN_OPEN_TO_ALL       = var.open_to_all_google_accounts ? "1" : "0"
          TZ                       = "Europe/Rome"
        }
        content {
          name  = env.key
          value = env.value
        }
      }

      volume_mounts {
        name       = "cache"
        mount_path = "/app/cache"
      }
      volume_mounts {
        name       = "jobs"
        mount_path = local.jobs_dir
      }
    }

    dynamic "volumes" {
      for_each = google_storage_bucket.data
      content {
        name = volumes.key
        gcs {
          bucket        = volumes.value.name
          read_only     = false
          mount_options = local.web_mount_options[volumes.key]
        }
      }
    }
  }

  # It writes in the buckets as soon as it starts
  depends_on = [google_storage_bucket_iam_member.web]
}

# Only IAP may call the service: a request that avoids it gets a 403. The account is Google's; it is
# created by hand once (README, stage 3)
resource "google_cloud_run_v2_service_iam_member" "iap" {
  project  = var.project_id
  name     = google_cloud_run_v2_service.web.name
  location = google_cloud_run_v2_service.web.location
  role     = "roles/run.invoker"
  member   = "serviceAccount:service-${var.project_number}@gcp-sa-iap.iam.gserviceaccount.com"
}

# The invitations: one grant per person. Removing an address from the list takes the access away
resource "google_iap_web_cloud_run_service_iam_member" "invited" {
  for_each = var.invited_users

  project                = var.project_id
  cloud_run_service_name = google_cloud_run_v2_service.web.name
  location               = google_cloud_run_v2_service.web.location
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = "user:${each.value}"
}

# Open access: anyone signed in with a Google account. Not allUsers: the app needs to know who is who, for
# the owner of a calculation and the limits per person. count makes the grant exist or not
resource "google_iap_web_cloud_run_service_iam_member" "everyone" {
  count = var.open_to_all_google_accounts ? 1 : 0

  project                = var.project_id
  cloud_run_service_name = google_cloud_run_v2_service.web.name
  location               = google_cloud_run_v2_service.web.location
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = "allAuthenticatedUsers"
}
