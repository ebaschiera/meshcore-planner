# The plan of dev, run by GitHub Actions with the identity of envs/prod/github.tf: it reads here too, with
# the same role. Apply prod first: the identity must exist
module "plan_reader" {
  source = "../../modules/plan_reader"

  project_id = module.project.project_id
  member     = "serviceAccount:${var.ci_plan_service_account}"
  objects = {
    reports_folder = { bucket = module.planner.data_buckets["jobs"], name = "out/" }
  }
}
