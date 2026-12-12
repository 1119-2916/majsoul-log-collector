output "data_bucket" {
  value       = google_storage_bucket.data.name
  description = "Name of the GCS data bucket (use as gs://<name>/...)"
}

output "muse_sa_email" {
  value       = google_service_account.muse.email
  description = "Service account email for muse-side scripts; mint a JSON key for this one"
}

output "vm_sa_email" {
  value       = google_service_account.vm.email
  description = "Service account email attached to the analyzer VM"
}

output "anthropic_secret_name" {
  value       = google_secret_manager_secret.anthropic_api_key.name
  description = "Fully qualified name of the Anthropic API key secret"
}

output "discord_secret_name" {
  value       = google_secret_manager_secret.discord_webhook_url.name
  description = "Fully qualified name of the Discord webhook URL secret"
}
