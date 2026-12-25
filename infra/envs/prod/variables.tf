variable "project_id" {
  description = "ID of the Google Cloud project (not its name or number). The project is created by hand."
  type        = string
}

variable "region" {
  description = "Region of every regional resource: buckets, image registry, Cloud Run, schedule."
  type        = string
  default     = "europe-west1"
}

variable "billing_account" {
  description = "ID of the billing account the budget watches, as XXXXXX-XXXXXX-XXXXXX."
  type        = string
  sensitive   = true # checked in modules/project
}

variable "budget_amount" {
  description = "Monthly spend that triggers the alerts, in whole units of the billing account's currency (EUR)."
  type        = number
  default     = 5
}

# The default is versioned on purpose: the git history says which image ran, and since when
# The cleanup policy of registry.tf may delete an old image still named here: move to a newer one first
variable "image_digest" {
  description = "Digest of the planner image to run, printed at the end of `docker push`."
  type        = string
  default     = "sha256:484e1412dc30d3874ea5a1fb030d47172550833421f412f2918f4d19575df739" # 9b5dc74, engine 5.4: outages of the MeshCore map, sightings before a repeater moved (PRs #30, #31)

  validation {
    condition     = can(regex("^sha256:[0-9a-f]{64}$", var.image_digest))
    error_message = "The digest must be sha256: followed by 64 hexadecimal digits (not a tag, not the local image ID)."
  }
}

# Personal data: the addresses go in terraform.tfvars, never here. They do appear in the plan and in the
# state. The checks of the values are in the modules
variable "invited_users" {
  description = "Google accounts allowed to use the web app, as lower-case email addresses."
  type        = set(string)
  default     = []
}

variable "data_uploaders" {
  description = "Google accounts allowed to copy the monthly map data to the cache bucket, as lower-case email addresses."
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
  description = "Days after which a calculation, shared or not, is deleted. The profile of a user goes the same time after their last calculation."
  type        = number
  default     = 120
}

# Personal data: in terraform.tfvars, never here
variable "privacy_contact" {
  description = "Who answers for the data of the users and how to reach them, shown in the privacy notice."
  type        = string
  default     = ""
}

variable "alert_email" {
  description = "Where to write when an automatic update stops. Empty: nobody is told."
  type        = string
  default     = ""
}

# In terraform.tfvars: who the repository belongs to is not a business of the code
variable "github_repository" {
  description = "Repository whose workflows may run the plan and push the image, as OWNER/NAME."
  type        = string
}

variable "github_repository_id" {
  description = "Number of that repository: gh api repos/OWNER/NAME -q .id"
  type        = string
}

variable "github_owner_id" {
  description = "Number of its owner: gh api repos/OWNER/NAME -q .owner.id"
  type        = string
}

