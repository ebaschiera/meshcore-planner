variable "project_id" {
  description = "ID of the Google Cloud project (not its name or number). The project is created by hand."
  type        = string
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

variable "services" {
  description = "APIs to enable. The default is what the planner uses."
  type        = set(string)
  default = [
    "artifactregistry.googleapis.com",
    "billingbudgets.googleapis.com",
    "cloudbilling.googleapis.com",
    "cloudscheduler.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "iap.googleapis.com",
    "monitoring.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "storage.googleapis.com",
    "sts.googleapis.com",
  ]
}
