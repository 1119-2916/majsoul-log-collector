variable "project_id" {
  type        = string
  description = "GCP project ID"
  default     = "mjsoul-auto-review"
}

variable "region" {
  type        = string
  description = "Default region for regional resources"
  default     = "asia-northeast1"
}

variable "zone" {
  type        = string
  description = "Default zone for the Spot VM"
  default     = "asia-northeast1-a"
}

variable "data_bucket_name" {
  type        = string
  description = "Name of the GCS bucket that holds raw bins, meta, epsilon results, decisions, and deep outputs"
  default     = "mjsoul-auto-review-data"
}

variable "vm_name" {
  type        = string
  description = "Name of the Spot VM that runs Epsilon and the LLM Agent"
  default     = "mlc-analyzer"
}

variable "vm_machine_type" {
  type        = string
  description = "Machine type for the analyzer VM"
  default     = "e2-standard-2"
}

variable "vm_disk_size_gb" {
  type        = number
  description = "Boot disk size in GB (needs ~2 GB for JDK + Epsilon + model + Python)"
  default     = 30
}

variable "enable_vm" {
  type        = bool
  description = "Create the analyzer VM. Keep false until Phase 2 (startup script and image are ready)."
  default     = false
}
