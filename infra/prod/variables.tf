variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "aws_profile" {
  description = "AWS CLI profile Terraform runs as (not the app's keys)."
  type        = string
  default     = "vaultech-terraform"
}

variable "aws_account_id" {
  type = string
}

variable "upload_allowed_origins" {
  type = list(string)
}
