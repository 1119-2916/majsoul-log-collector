resource "google_storage_bucket" "data" {
  name     = var.data_bucket_name
  location = var.region

  uniform_bucket_level_access = true
  storage_class               = "STANDARD"
  force_destroy               = false

  versioning {
    enabled = false
  }

  # Move large infrequently-accessed objects to Nearline after 90 days to cut
  # storage cost. Objects are still available, just with higher per-read fees.
  lifecycle_rule {
    condition {
      age = 90
    }
    action {
      type          = "SetStorageClass"
      storage_class = "NEARLINE"
    }
  }
}
