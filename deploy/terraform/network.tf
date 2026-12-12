# Cloud NAT lets the analyzer VM reach external APIs (OpenAI, Discord
# webhook, apt / pip mirrors) without a public IP. Per AGENTS.md, no
# cloud resource is given a public IP by default — Cloud NAT is the
# egress path.
#
# Cost: ~$1.50/month for the gateway + $0.045/GB processed. Volume here
# is small (model/library downloads + API calls), so a few dollars/month
# max.

resource "google_compute_router" "egress" {
  name    = "mlc-egress-router"
  region  = var.region
  network = "default"
}

resource "google_compute_router_nat" "egress" {
  name                               = "mlc-egress-nat"
  router                             = google_compute_router.egress.name
  region                             = var.region
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "ALL_SUBNETWORKS_ALL_IP_RANGES"

  log_config {
    enable = false
    filter = "ERRORS_ONLY"
  }
}
