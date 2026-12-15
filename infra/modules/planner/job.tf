locals {
  job_memory_mb = 4096 # what the planner may use: it stops by itself before going past it
  jobs_dir      = "/app/jobs"

  # Cloud Run mounts the buckets with gcsfuse. The image runs as user 1000, not root: without these
  # options it might not be allowed to write
  mount_options = ["uid=1000", "gid=1000", "implicit-dirs"]

  # The calculation reads the terrain tiles (.npy, 50 MB each) in small pieces, through a memory map:
  # through gcsfuse every piece is a request to the bucket (the first links of Santa Fosca took 32 s in
  # the cloud, about 1 s at home).
  # With this cache a file read in part is downloaded whole, in parallel, into a volume in memory, and
  # read from there. A calculation reads about 0.8 GB (Santa Fosca, 2026-12-15); past the size the
  # least recently used files are dropped. The volume is a little larger than the cache, and the
  # container gets the memory of both on top of the planner's
  file_cache_mb    = 2048
  file_cache_disk  = "fuse-cache"
  file_cache_limit = local.file_cache_mb + 256
  job_cache_mount_options = concat(local.mount_options, [
    "cache-dir=cr-volume:${local.file_cache_disk}",
    "file-cache-max-size-mb=${local.file_cache_mb}",
    "file-cache-cache-file-for-range-read=true",
  ])
}

# A job runs to completion and stops: nothing is paid between one execution and the next
resource "google_cloud_run_v2_job" "planner" {
  project  = var.project_id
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
        # By digest, not by tag: a new push does not change what runs (variables.tf)
        image = var.image

        # Replaces the CMD of the Dockerfile, which starts the web app. The calculation to run is the only
        # argument and every execution gives its own (`--args ID`): without one the command fails
        command = ["python", "-m", "mcplan.jobs"]

        resources {
          limits = {
            cpu    = "4" # the planner uses 4 worker processes
            memory = "${local.job_memory_mb + local.file_cache_limit}Mi"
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
          value = local.bot_extract
        }
        env {
          name  = "MCPLAN_ANALYZER_HISTORY"
          value = local.analyzer_history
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
        volume_mounts {
          name       = local.file_cache_disk # used by gcsfuse; mounted as the documentation shows it
          mount_path = "/tmp/fuse-cache"
        }
      }

      # One volume per data bucket
      dynamic "volumes" {
        for_each = google_storage_bucket.data
        content {
          name = volumes.key
          gcs {
            bucket    = volumes.value.name
            read_only = false # the cache too: the planner refreshes the repeater map every 24 h
            # the calculations are written and read by the web app at the same time: no file cache there
            mount_options = volumes.key == "cache" ? local.job_cache_mount_options : local.mount_options
          }
        }
      }

      volumes {
        name = local.file_cache_disk
        empty_dir {
          medium     = "MEMORY"
          size_limit = "${local.file_cache_limit}Mi"
        }
      }
    }
  }

  # The job must not start before it can read the buckets
  depends_on = [google_storage_bucket_iam_member.planner]
}
