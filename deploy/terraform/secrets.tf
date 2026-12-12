# Secret containers are declared here; the actual values (API key, webhook URL)
# are set by the user through the GCP console or `gcloud secrets versions add`.
# Terraform never sees the secret values.

resource "google_secret_manager_secret" "anthropic_api_key" {
  secret_id = "anthropic-api-key"

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "discord_webhook_url" {
  secret_id = "discord-webhook-url"

  replication {
    auto {}
  }
}
