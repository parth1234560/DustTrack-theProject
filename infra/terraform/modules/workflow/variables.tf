
variable "name_prefix" {
  description = "Prefix for workflow resources"
  type        = string
}

variable "inspections_table_name" {
  description = "DynamoDB table storing inspection records"
  type        = string
}

variable "segments_table_name" {
  description = "DynamoDB table storing road segment records"
  type        = string
}

variable "image_hashes_table_name" {
  description = "DynamoDB table storing unique uploaded image hashes"
  type        = string
}

variable "photo_bucket_name" {
  description = "Private S3 bucket used for uploaded inspection photos"
  type        = string
}

variable "bedrock_model_id" {
  description = "Amazon Bedrock model used by the MVP image-analysis workflow"
  type        = string
}
