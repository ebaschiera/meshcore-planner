locals {
  job_memory_mb = 4096
  jobs_dir      = "/app/jobs"

  # Cloud Run mounts the buckets with gcsfuse. The image runs as user 1000, not root: without these
  # options it might not be allowed to write
  mount_options = ["uid=1000", "gid=1000", "implicit-dirs"]
}

# A job runs to completion and stops: nothing is paid between one execution and the next
resource "google_cloud_run_v2_job" "planner" {
  name     = "mcplan-report"
  location = var.region

  deletion_protection = false # holds no data: it can be deleted and created again

  template {
    template {
      service_account = google_service_account.planner.email

      # The two limits to the cost of one execution: how long it lasts and how often it is repeated
      timeout     = "1800s"
      max_retries = 0

      containers {
        # By digest, not by tag: a new push does not change what runs. The cleanup policy of
        # registry.tf may delete an old image still named here: move to a newer one first
        image = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}/mcplan@${var.image_digest}"

        # Replaces the CMD of the Dockerfile, which starts the web app. The calculation to run is the only
        # argument and every execution gives its own (`--args ID`): without one the command fails
        command = ["python", "-m", "mcplan.jobs"]

        resources {
          limits = {
            cpu    = "4" # the planner uses 4 worker processes
            memory = "${local.job_memory_mb}Mi"
          }
        }

        env {
          name  = "TZ"
          value = "Europe/Rome"
        }
        env {
          name  = "MCPLAN_OUT" # the calculations are in out/jobs/ID/
          value = "${local.jobs_dir}/out"
        }
        env {
          name  = "MCPLAN_LOG_EVERY_S" # a bucket accepts about one write a second of the same file
          value = "3"
        }
        env {
          name  = "MCPLAN_BOT_DB"
          value = "${local.jobs_dir}/bot/observed.db"
        }
        env {
          name  = "MCPLAN_ANALYZER_HISTORY"
          value = "${local.jobs_dir}/analyzer/history.json"
        }
        env {
          name  = "MCPLAN_MEM_LIMIT_MB" # the planner stops by itself before running out of memory
          value = tostring(local.job_memory_mb)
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

      # One volume per data bucket
      dynamic "volumes" {
        for_each = google_storage_bucket.data
        content {
          name = volumes.key
          gcs {
            bucket        = volumes.value.name
            read_only     = false # the cache too: the planner refreshes the repeater map every 24 h
            mount_options = local.mount_options
          }
        }
      }
    }
  }

  # The job must not start before it can read the buckets
  depends_on = [google_project_service.enabled, google_storage_bucket_iam_member.planner]
}
