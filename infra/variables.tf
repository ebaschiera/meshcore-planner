variable "project_id" {
  description = "ID of the Google Cloud project (not its name or number). The project is created by hand."
  type        = string
}

variable "region" {
  description = "Region of every regional resource: bucket, image registry and, later, Cloud Run."
  type        = string
  default     = "europe-west1"
}

variable "billing_account" {
  description = "ID of the billing account the budget watches, as XXXXXX-XXXXXX-XXXXXX."
  type        = string
  sensitive   = true # hidden in plan and apply output, but still in clear text in the state

  validation {
    condition     = can(regex("^[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}$", var.billing_account))
    error_message = "The billing account must look like 012345-6789AB-CDEF01, without \"billingAccounts/\"."
  }
}

variable "budget_amount" {
  description = "Monthly spend that triggers the alerts, in whole units of the billing account's currency (EUR)."
  type        = number
  default     = 5

  validation {
    condition     = var.budget_amount >= 1 && floor(var.budget_amount) == var.budget_amount
    error_message = "The budget must be a whole number, at least 1."
  }
}

# The default is versioned on purpose: the git history says which image ran, and since when
variable "image_digest" {
  description = "Digest of the planner image to run, printed at the end of `docker push`."
  type        = string
  default     = "sha256:e25835825431bed7df0b19de6b6d92b64d9638e730a5e2a6aa30e54bf02dc4f2" # tappa34b

  validation {
    condition     = can(regex("^sha256:[0-9a-f]{64}$", var.image_digest))
    error_message = "The digest must be sha256: followed by 64 hexadecimal digits (not a tag, not the local image ID)."
  }
}

# A set, not a list: no duplicates and no order, as for_each wants. Personal data: the addresses go in
# terraform.tfvars, never here. They do appear in the plan and in the state
variable "invited_users" {
  description = "Google accounts allowed to use the web app, as lower-case email addresses."
  type        = set(string)
  default     = []

  validation {
    condition     = alltrue([for u in var.invited_users : can(regex("^[^@\\sA-Z]+@[^@\\sA-Z]+\\.[^@\\sA-Z]+$", u))])
    error_message = "Every invited user must be a lower-case email address, without \"user:\"."
  }
}
