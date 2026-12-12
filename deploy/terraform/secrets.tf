# Secret containers are declared here; the actual values (API key, webhook URL)
# are set by the user through the GCP console or `gcloud secrets versions add`.
# Terraform never sees the secret values.

resource "google_secret_manager_secret" "openai_api_key" {
  secret_id = "openai-api-key"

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

# Epsilon reviewer "owner" cookie. A 43-char base64url string identifies
# which account's analyses are shown in the UI. Generated once:
#   openssl rand -base64 32 | tr '+/' '-_' | tr -d '='
# Rotating this value makes previously-created results invisible, so
# don't rotate casually.
resource "google_secret_manager_secret" "epsilon_owner_key" {
  secret_id = "epsilon-reviewer-owner-key"

  replication {
    auto {}
  }
}
