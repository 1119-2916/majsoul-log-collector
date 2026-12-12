# muse-side service account: runs on the muse scheduler host.
# Needs to push bins/meta to the data bucket, pull results back, and start/stop
# the analyzer VM via gcloud compute ssh.
resource "google_service_account" "muse" {
  account_id   = "mlc-muse"
  display_name = "mlc muse scheduler"
  description  = "Used by the muse scheduler to upload data, trigger the VM, and read results"
}

# VM-side service account: attached to the analyzer VM.
# Needs read/write access to the data bucket and read access to the secrets
# (anthropic-api-key, discord-webhook-url).
resource "google_service_account" "vm" {
  account_id   = "mlc-vm"
  display_name = "mlc analyzer VM runtime"
  description  = "Attached to the analyzer VM; reads bins, writes results, fetches secrets"
}

# muse SA: data bucket read/write
resource "google_storage_bucket_iam_member" "muse_bucket_rw" {
  bucket = google_storage_bucket.data.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.muse.email}"
}

# muse SA: start/stop the analyzer VM (broad role — narrow later if needed)
resource "google_project_iam_member" "muse_compute_admin" {
  project = var.project_id
  role    = "roles/compute.instanceAdmin.v1"
  member  = "serviceAccount:${google_service_account.muse.email}"
}

# muse SA: SSH into the VM via IAP tunnel (no public IP needed on the VM)
resource "google_project_iam_member" "muse_iap_tunnel" {
  project = var.project_id
  role    = "roles/iap.tunnelResourceAccessor"
  member  = "serviceAccount:${google_service_account.muse.email}"
}

resource "google_project_iam_member" "muse_os_login" {
  project = var.project_id
  role    = "roles/compute.osLogin"
  member  = "serviceAccount:${google_service_account.muse.email}"
}

# muse SA: can use the VM SA (needed to set service_account on an instance)
resource "google_service_account_iam_member" "muse_act_as_vm" {
  service_account_id = google_service_account.vm.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.muse.email}"
}

# VM SA: data bucket read/write
resource "google_storage_bucket_iam_member" "vm_bucket_rw" {
  bucket = google_storage_bucket.data.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.vm.email}"
}

# VM SA: read Secret Manager secrets listed in secrets.tf
resource "google_secret_manager_secret_iam_member" "vm_openai_access" {
  secret_id = google_secret_manager_secret.openai_api_key.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

resource "google_secret_manager_secret_iam_member" "vm_discord_access" {
  secret_id = google_secret_manager_secret.discord_webhook_url.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

resource "google_secret_manager_secret_iam_member" "vm_epsilon_owner_access" {
  secret_id = google_secret_manager_secret.epsilon_owner_key.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}
