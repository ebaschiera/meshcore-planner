variable "project_id" {
  description = "ID of the Google Cloud project. Read it from the project module, so that everything waits for the APIs."
  type        = string
}

variable "project_number" {
  description = "Number of the same project: it names the account of IAP and the audience of its tokens."
  type        = string
}

variable "region" {
  description = "Region of the buckets, of Cloud Run and of the schedule."
  type        = string
}

variable "image" {
  description = "Full name of the planner image, by digest: REGISTRY/mcplan@sha256:..."
  type        = string

  # A tag (":latest") can move under a running service: only a digest says exactly what runs
  validation {
    condition     = can(regex("^[a-z0-9.-]+-docker\\.pkg\\.dev/[^@]+@sha256:[0-9a-f]{64}$", var.image))
    error_message = "The image must be an Artifact Registry name followed by @sha256: and 64 hexadecimal digits."
  }
}

# A set, not a list: no duplicates and no order, as for_each wants. Personal data: the addresses go in
# terraform.tfvars, never in the code. They do appear in the plan and in the state
variable "invited_users" {
  description = "Google accounts allowed to use the web app, as lower-case email addresses."
  type        = set(string)
  default     = []

  validation {
    condition     = alltrue([for u in var.invited_users : can(regex("^[^@\\sA-Z]+@[^@\\sA-Z]+\\.[^@\\sA-Z]+$", u))])
    error_message = "Every invited user must be a lower-case email address, without \"user:\"."
  }
}

variable "open_to_all_google_accounts" {
  description = "Let every Google account use the web app, not only the invited ones. The invitations stay, and count again when this is turned off."
  type        = bool
  default     = false
}

variable "max_total_per_day" {
  description = "Calculations started in a day by all the users together, 0 = no limit. With open access, the cap on what the jobs cost in a day."
  type        = number
  default     = 30

  validation {
    condition     = var.max_total_per_day >= 0 && floor(var.max_total_per_day) == var.max_total_per_day
    error_message = "max_total_per_day must be a whole number, 0 or more."
  }
}

variable "data_uploaders" {
  description = "Google accounts allowed to copy data from the home server, as lower-case email addresses."
  type        = set(string)
  default     = []

  validation {
    condition     = alltrue([for u in var.data_uploaders : can(regex("^[^@\\sA-Z]+@[^@\\sA-Z]+\\.[^@\\sA-Z]+$", u))])
    error_message = "Every uploader must be a lower-case email address, without \"user:\"."
  }
}

variable "keep_days" {
  description = "Days after which a calculation, shared or not, is deleted. The profile of a user goes the same time after their last calculation."
  type        = number
  default     = 120

  # A small number typed by mistake would delete nearly everything within a day
  validation {
    condition     = var.keep_days >= 30 && floor(var.keep_days) == var.keep_days
    error_message = "keep_days must be a whole number of days, at least 30."
  }
}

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

variable "schedule_paused" {
  description = "Keep the daily reading of the analyzer paused: the job is there, but only runs when started by hand."
  type        = bool
  default     = false
}

variable "soft_delete_days" {
  description = "Days a deleted object can still be recovered, and is still paid for. Null keeps the default of Google (7); 0 turns it off."
  type        = number
  default     = null

  validation {
    condition     = var.soft_delete_days == null || var.soft_delete_days == 0 || (var.soft_delete_days >= 7 && var.soft_delete_days <= 90)
    error_message = "soft_delete_days must be 0 or between 7 and 90, as Google accepts."
  }
}
