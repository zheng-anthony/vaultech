terraform {
  required_version = ">= 1.5.0" # import blocks

  backend "local" {
    path = "terraform.tfstate"
  }

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region              = var.aws_region
  profile             = var.aws_profile
  allowed_account_ids = [var.aws_account_id] # refuses to run against the wrong account
}

module "vaultech" {
  source = "../modules/vaultech"

  environment            = "prod"
  files_bucket_name      = "vaultech-prod-files-${var.aws_account_id}-us-east-1-an"
  upload_allowed_origins = var.upload_allowed_origins
}

output "uploads_queue_url" {
  value = module.vaultech.uploads_queue_url
}
