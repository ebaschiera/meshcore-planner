# A module says which providers it needs, never how they are configured: that is up to the
# configuration that uses it (envs/*/providers.tf)
terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 8.12"
    }
  }
}
