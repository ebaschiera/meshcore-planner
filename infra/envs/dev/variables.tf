variable "project_id" {
  description = "ID of the dev project, created by hand. Not the one of prod."
  type        = string
}

variable "region" {
  description = "Region of every regional resource. The same as prod: the images are read from there."
  type        = string
  default     = "europe-west1"
}

variable "billing_account" {
  description = "ID of the billing account the budget watches, as XXXXXX-XXXXXX-XXXXXX. The same as prod."
  type        = string
  sensitive   = true # checked in modules/project
}

variable "budget_amount" {
  description = "Monthly spend that triggers the alerts, in EUR. Dev does almost nothing while nobody uses it."
  type        = number
  default     = 2
}

variable "registry_project" {
  description = "Project of the image registry, that is prod."
  type        = string
  default     = "meshcore-planner"
}

variable "registry_repository" {
  description = "Name of the image registry in that project (envs/prod/registry.tf)."
  type        = string
  default     = "mcplan"
}

# A digest of its own: a new image goes here first, and to prod (envs/prod/variables.tf) once it works.
# The cleanup policy of the registry may delete an old image still named here: move to a newer one first
variable "image_digest" {
  description = "Digest of the planner image to run, printed at the end of `docker push`."
  type        = string
  default     = "sha256:9f8bda72445d95813f13a85178eccdec1e130a24dd45a1564be3c8ee8746f6fa" # 64c64fe, engine 5.3: DEM points off buildings, satellite links (PRs #20, #21)

  validation {
    condition     = can(regex("^sha256:[0-9a-f]{64}$", var.image_digest))
    error_message = "The digest must be sha256: followed by 64 hexadecimal digits (not a tag, not the local image ID)."
  }
}

# Personal data: in terraform.tfvars, never here
variable "invited_users" {
  description = "Google accounts allowed to use the dev web app, as lower-case email addresses."
  type        = set(string)
  default     = []
}

variable "open_to_all_google_accounts" {
  description = "Let every Google account use the web app, not only the invited ones."
  type        = bool
  default     = false
}

variable "max_total_per_day" {
  description = "Calculations started in a day by all the users together, 0 = no limit."
  type        = number
  default     = 30
}

variable "keep_days" {
  description = "Days after which a calculation is deleted. Shorter than prod: in dev there is only testing."
  type        = number
  default     = 30
}

variable "privacy_contact" {
  description = "Who answers for the data of the users, shown in the privacy notice."
  type        = string
  default     = ""
}

variable "ci_plan_service_account" {
  description = "Identity with which GitHub Actions runs the plan (output github_service_accounts of prod)."
  type        = string
  default     = "mcplan-ci-plan@meshcore-planner.iam.gserviceaccount.com"
}

