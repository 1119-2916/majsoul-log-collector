# Analyzer Spot VM.
# Created only when var.enable_vm = true. Phase 0 leaves this off so the
# project can scaffold storage, SAs, and secrets without an instance.
# Phase 2 flips enable_vm = true after the startup script and image are ready.

resource "google_compute_instance" "analyzer" {
  count = var.enable_vm ? 1 : 0

  name         = var.vm_name
  machine_type = var.vm_machine_type
  zone         = var.zone

  # Spot pricing with graceful STOP on preemption (not DELETE), so the disk
  # survives and the next start resumes quickly.
  scheduling {
    provisioning_model          = "SPOT"
    preemptible                 = true
    automatic_restart           = false
    instance_termination_action = "STOP"
  }

  boot_disk {
    initialize_params {
      image = "projects/ubuntu-os-cloud/global/images/family/ubuntu-2404-lts-amd64"
      size  = var.vm_disk_size_gb
      type  = "pd-balanced"
    }
  }

  # No public IP. muse connects via gcloud compute ssh --tunnel-through-iap.
  network_interface {
    network    = "default"
    subnetwork = null
  }

  service_account {
    email  = google_service_account.vm.email
    scopes = ["cloud-platform"]
  }

  metadata = {
    enable-oslogin = "TRUE"
    gcs-bucket     = var.data_bucket_name
    startup-script = file("${path.module}/../vm/startup.sh")
  }

  # Keep Terraform out of the way for operational start/stop and for
  # markers that the running startup script may update.
  lifecycle {
    ignore_changes = [
      desired_status,
    ]
  }

  tags = ["mlc-analyzer"]
}
