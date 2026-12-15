terraform {
  # Any 1.x from 1.17 on, never 2.0
  required_version = "~> 1.17"

  # Where the state lives. Variables are not allowed here: Terraform reads this block before them
  backend "gcs" {
    bucket = "meshcore-planner-tfstate" # created by state.tf
    prefix = "base"                     # one folder per environment; "base" is prod, from before the modules
  }

  required_providers {
    google = {
      source = "hashicorp/google"
      # Any 8.x from 8.12 on, never 9.0: major versions may break the code.
      # The exact version in use is pinned by .terraform.lock.hcl
      version = "~> 8.12"
    }
  }
}
