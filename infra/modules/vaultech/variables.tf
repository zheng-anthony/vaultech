variable "name_prefix" {
  description = "Prefix for every resource name."
  type        = string
  default     = "vaultech"
}

variable "environment" {
  description = "dev or prod. Part of the queue and IAM names."
  type        = string
}

variable "files_bucket_name" {
  description = "Globally unique name of the uploads bucket."
  type        = string
}

variable "upload_allowed_origins" {
  description = "Browser origins allowed to PUT files straight to the bucket (no trailing slash)."
  type        = list(string)
}
