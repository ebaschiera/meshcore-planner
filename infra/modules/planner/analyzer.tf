# One reading a day of the MeshCore Italia analyzer. A repeater far from the bot counts as verified when the
# analyzer heard it on 3 of the last 7 days, and the list only tells the last time: the days are known only
# by reading it every day. At home the web app does it; here nothing runs between two requests.
#
# Three parts: a small job that reads, a schedule that starts it, and the identity of the schedule. The job
# also checks that the data sent from home are recent (mcplan/watch.py): alerts.tf sends the email.

locals {
  # also read by the planner (job.tf)
  analyzer_history = "${local.jobs_dir}/analyzer/history.json"
  bot_extract      = "${local.jobs_dir}/bot/observed.db"
}

resource "google_cloud_run_v2_job" "analyzer" {
  project  = var.project_id
  name     = "mcplan-analyzer"
  location = var.region

  deletion_protection = false # holds no data

  template {
    template {
      service_account = google_service_account.planner.email # the calculations write the same file

      timeout     = "300s"
      max_retries = 2 # the analyzer may be down for a moment

      containers {
        image   = google_cloud_run_v2_job.planner.template[0].template[0].containers[0].image
        command = ["python", "-m", "mcplan.watch"]

        resources {
          limits = {
            cpu    = "1"
            memory = "512Mi"
          }
        }

        env {
          name  = "MCPLAN_ANALYZER_HISTORY"
          value = local.analyzer_history
        }
        env {
          name  = "MCPLAN_BOT_DB"
          value = local.bot_extract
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
            read_only     = volumes.key == "cache" # here it only looks at the age of the files
            mount_options = local.mount_options
          }
        }
      }
    }
  }

  depends_on = [google_storage_bucket_iam_member.planner]
}

# The schedule starts the job with a call to the Cloud Run API, so it needs an identity of its own
resource "google_service_account" "scheduler" {
  project      = var.project_id
  account_id   = "mcplan-scheduler"
  display_name = "MeshCore planner schedules"
}

# On this job only. "invoker" starts it as it is: unlike the role of the web app ("with overrides") it
# cannot change the command or the arguments
resource "google_cloud_run_v2_job_iam_member" "scheduler" {
  project  = var.project_id
  name     = google_cloud_run_v2_job.analyzer.name
  location = google_cloud_run_v2_job.analyzer.location
  role     = "roles/run.invoker"
  member   = google_service_account.scheduler.member
}

resource "google_cloud_scheduler_job" "analyzer" {
  project     = var.project_id
  name        = "mcplan-analyzer-daily"
  description = "Daily reading of the MeshCore Italia analyzer"
  region      = var.region

  # Late in the day, and in UTC like the days of the history: whoever was heard today has today as the
  # last time. Read in the morning, those heard again after midnight would lose the day before
  schedule  = "30 23 * * *"
  time_zone = "Etc/UTC"

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/${google_cloud_run_v2_job.analyzer.id}:run"

    # An access token, as for every Google API. "oidc_token" is for services of one's own
    oauth_token {
      service_account_email = google_service_account.scheduler.email
    }
  }

  # In dev the job is started by hand: nobody sends it the bot data, it would fail every evening
  paused = var.schedule_paused

  # This repeats the start of the job when the call fails, max_retries above the reading itself
  retry_config {
    retry_count = 3
  }

  depends_on = [google_cloud_run_v2_job_iam_member.scheduler]
}
