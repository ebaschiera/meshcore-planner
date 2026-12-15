# One email when something that runs by itself stops. A single alert for everything: from September 2027
# Google charges about 0.35 $ a month for each.
#
# It reads the log of the daily job (analyzer.tf), which also checks the data sent from home, and of the
# schedule that starts it. A job that never starts because the schedule was deleted or paused goes unseen.

resource "google_monitoring_notification_channel" "email" {
  count = var.alert_email == "" ? 0 : 1

  project      = var.project_id
  display_name = "MeshCore planner alerts"
  type         = "email"
  labels       = { email_address = var.alert_email }
}

# Only with somebody to tell: an alert nobody reads would still be paid
resource "google_monitoring_alert_policy" "daily" {
  count = var.alert_email == "" ? 0 : 1

  project      = var.project_id
  display_name = "MeshCore planner: daily data"
  combiner     = "OR"

  conditions {
    display_name = "Error in the daily job or in its schedule"

    condition_matched_log {
      filter = <<-EOT
        severity>=ERROR AND (
          (resource.type="cloud_run_job" AND resource.labels.job_name="${google_cloud_run_v2_job.analyzer.name}")
          OR resource.type="cloud_scheduler_job"
        )
      EOT
    }
  }

  alert_strategy {
    # The job runs once a day: at most one email a day while the problem lasts
    notification_rate_limit {
      period = "72000s"
    }
    auto_close = "172800s"
  }

  notification_channels = [google_monitoring_notification_channel.email[0].id]

  # The text of the email, for whoever set it up and forgot about it: in Italian like the messages of the job
  documentation {
    mime_type = "text/markdown"
    content   = <<-EOT
      Un aggiornamento automatico del planner non è riuscito. Il motivo è nel log del job `${google_cloud_run_v2_job.analyzer.name}`:

      `gcloud logging read 'resource.labels.job_name="${google_cloud_run_v2_job.analyzer.name}" AND severity>=ERROR' --project ${var.project_id} --freshness=2d`

      - Estratto del bot o riquadri vecchi: guardare i log in `cache/` sul server di casa.
      - Lettura dell'analyzer fallita: di solito basta aspettare il giorno dopo.

      Intanto i calcoli funzionano, ma con dati vecchi.
    EOT
  }
}
