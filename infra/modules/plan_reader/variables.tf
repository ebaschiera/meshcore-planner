variable "project_id" {
  description = "Project whose resources the plan reads."
  type        = string
}

variable "member" {
  description = "Who runs the plan, as serviceAccount:EMAIL."
  type        = string
}

variable "objects" {
  description = "Objects created by Terraform, which the plan must read back: a short name for each, with bucket and object name."
  type = map(object({
    bucket = string
    name   = string
  }))
  default = {}
}
