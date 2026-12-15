# Where every resource was before the modules (2026-12-15). Without these blocks Terraform would see a
# resource gone and a new one with the same contents, and would destroy and create it again: the buckets
# with all their data among them (deletion_policy would stop it, with an error).
#
# A moved block only changes the address in the state. Once applied it could go, but it costs nothing and
# protects whoever applies an older copy of the state: it stays.

moved {
  from = google_project_service.enabled
  to   = module.project.google_project_service.enabled
}

moved {
  from = google_billing_budget.monthly
  to   = module.project.google_billing_budget.monthly
}

moved {
  from = google_storage_bucket.data
  to   = module.planner.google_storage_bucket.data
}

moved {
  from = google_storage_bucket_object.reports_folder
  to   = module.planner.google_storage_bucket_object.reports_folder
}

moved {
  from = google_service_account.planner
  to   = module.planner.google_service_account.planner
}

moved {
  from = google_storage_bucket_iam_member.planner
  to   = module.planner.google_storage_bucket_iam_member.planner
}

moved {
  from = google_cloud_run_v2_job.planner
  to   = module.planner.google_cloud_run_v2_job.planner
}

moved {
  from = google_service_account.web
  to   = module.planner.google_service_account.web
}

moved {
  from = google_storage_bucket_iam_member.web
  to   = module.planner.google_storage_bucket_iam_member.web
}

moved {
  from = google_cloud_run_v2_job_iam_member.web
  to   = module.planner.google_cloud_run_v2_job_iam_member.web
}

moved {
  from = google_cloud_run_v2_service.web
  to   = module.planner.google_cloud_run_v2_service.web
}

moved {
  from = google_cloud_run_v2_service_iam_member.iap
  to   = module.planner.google_cloud_run_v2_service_iam_member.iap
}

moved {
  from = google_iap_web_cloud_run_service_iam_member.invited
  to   = module.planner.google_iap_web_cloud_run_service_iam_member.invited
}

moved {
  from = google_cloud_run_v2_job.analyzer
  to   = module.planner.google_cloud_run_v2_job.analyzer
}

moved {
  from = google_service_account.scheduler
  to   = module.planner.google_service_account.scheduler
}

moved {
  from = google_cloud_run_v2_job_iam_member.scheduler
  to   = module.planner.google_cloud_run_v2_job_iam_member.scheduler
}

moved {
  from = google_cloud_scheduler_job.analyzer
  to   = module.planner.google_cloud_scheduler_job.analyzer
}

moved {
  from = google_service_account.uploader
  to   = module.planner.google_service_account.uploader
}

moved {
  from = google_storage_bucket_iam_member.uploader
  to   = module.planner.google_storage_bucket_iam_member.uploader
}

moved {
  from = google_service_account_iam_member.uploader
  to   = module.planner.google_service_account_iam_member.uploader
}

moved {
  from = google_storage_bucket_iam_member.uploader_bot
  to   = module.planner.google_storage_bucket_iam_member.uploader_bot
}

moved {
  from = google_monitoring_notification_channel.email
  to   = module.planner.google_monitoring_notification_channel.email
}

moved {
  from = google_monitoring_alert_policy.daily
  to   = module.planner.google_monitoring_alert_policy.daily
}

# 5.2: the alert exists only with an alert_email, so it became a list of zero or one. A chain of moves
# (the one above, then this) is allowed; two moves to the same address are not
moved {
  from = module.planner.google_monitoring_alert_policy.daily
  to   = module.planner.google_monitoring_alert_policy.daily[0]
}
