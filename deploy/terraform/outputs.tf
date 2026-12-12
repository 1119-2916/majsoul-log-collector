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

output "openai_secret_name" {
  value       = google_secret_manager_secret.openai_api_key.name
  description = "Fully qualified name of the OpenAI API key secret"
}

output "discord_secret_name" {
  value       = google_secret_manager_secret.discord_webhook_url.name
  description = "Fully qualified name of the Discord webhook URL secret"
}

output "epsilon_owner_key_secret_name" {
  value       = google_secret_manager_secret.epsilon_owner_key.name
  description = "Fully qualified name of the Epsilon reviewer owner cookie secret"
}
