variable "region" {
  description = "AWS region (must be one where Textract is available)"
  type        = string
  default     = "us-east-1"
}

variable "name" {
  description = "Name prefix for all resources"
  type        = string
  default     = "textract-onepager"
}

variable "stage_name" {
  description = "API Gateway stage name"
  type        = string
  default     = "prod"
}

variable "max_bytes" {
  description = "Max raw document size in bytes (Lambda sync payload is 6 MB incl. base64 overhead)"
  type        = number
  default     = 4500000
}

variable "features" {
  description = "Textract FeatureTypes, comma separated (FORMS, TABLES, LAYOUT, SIGNATURES)"
  type        = string
  default     = "FORMS,TABLES"
}

variable "lambda_memory_mb" {
  type    = number
  default = 512
}

variable "lambda_timeout_s" {
  description = "Keep below 30s (HTTP API integration timeout)"
  type        = number
  default     = 29
}

variable "throttle_rate_limit" {
  description = "Steady-state requests per second for the API stage"
  type        = number
  default     = 10
}

variable "throttle_burst_limit" {
  type    = number
  default = 20
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "enable_iam_auth" {
  description = "Require SigV4 (AWS_IAM) auth on the route. Recommended for production."
  type        = bool
  default     = false
}

variable "tags" {
  type    = map(string)
  default = {}
}
