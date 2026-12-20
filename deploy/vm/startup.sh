#!/bin/bash
# Analyzer VM bootstrap. GCE runs this via the startup-script metadata on
# every boot; the first boot does the actual install, subsequent boots
# short-circuit on the completion markers under /opt/mlc/.markers/.
#
# Reads from instance metadata:
#   attributes/gcs-bucket  — the data bucket name
# Reads from Secret Manager (via the attached VM service account):
#   epsilon-reviewer-owner-key  — 43-char base64url cookie
#
# The Epsilon jar / model / catalog must be present under
#   gs://<bucket>/artifacts/epsilon/{reviewer.jar,catalog.json,models/...}
# before the VM is first started. See deploy/vm/README.md for the
# layout and upload steps.

set -euo pipefail
exec > >(tee -a /var/log/mlc-startup.log) 2>&1

MARKER_DIR=/opt/mlc/.markers
mkdir -p "$MARKER_DIR"

log() { echo "[$(date -Iseconds)] $*"; }
done_once() { [[ -f "$MARKER_DIR/$1" ]]; }
mark() { touch "$MARKER_DIR/$1"; }

md() {
  curl -fsS -H 'Metadata-Flavor: Google' \
    "http://metadata.google.internal/computeMetadata/v1/$1"
}

BUCKET="$(md instance/attributes/gcs-bucket)"
PROJECT="$(md project/project-id)"
log "bucket=$BUCKET project=$PROJECT"

# ---- 1) Temurin JDK 21 ------------------------------------------------
if ! done_once jdk21; then
  log "installing Temurin JDK 21"
  apt-get update
  apt-get install -y --no-install-recommends \
    wget apt-transport-https gnupg ca-certificates curl
  install -d -m 0755 /etc/apt/keyrings
  wget -qO - https://packages.adoptium.net/artifactory/api/gpg/key/public \
    | gpg --dearmor -o /etc/apt/keyrings/adoptium.gpg
  codename="$(awk -F= '/^UBUNTU_CODENAME=/ {print $2}' /etc/os-release)"
  cat > /etc/apt/sources.list.d/adoptium.list <<EOF
deb [signed-by=/etc/apt/keyrings/adoptium.gpg] https://packages.adoptium.net/artifactory/deb $codename main
EOF
  apt-get update
  apt-get install -y --no-install-recommends temurin-21-jdk
  mark jdk21
fi

# ---- 2) Python 3 + venv + packages ------------------------------------
if ! done_once python; then
  log "installing Python packages"
  apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv python3-full git \
    fonts-noto-cjk
  python3 -m venv /opt/mlc/venv
  /opt/mlc/venv/bin/pip install --upgrade pip
  /opt/mlc/venv/bin/pip install \
    google-cloud-storage \
    google-cloud-secret-manager \
    openai \
    requests \
    Pillow
  mark python
fi

# ---- 2a) xiangting (牌効率計算) ---------------------------------------
# Kept as its own idempotent block so existing VMs pick it up on next
# boot without having to clear the python marker.
if ! done_once xiangting; then
  log "installing xiangting"
  /opt/mlc/venv/bin/pip install xiangting
  mark xiangting
fi

# ---- 2a2) matplotlib + numpy (分布グラフ描画) -------------------------
if ! done_once matplotlib; then
  log "installing matplotlib"
  /opt/mlc/venv/bin/pip install matplotlib numpy
  mark matplotlib
fi

# ---- 2b) Repo checkout (git pull every boot to keep analyze.py fresh) --
REPO_URL="https://github.com/1119-2916/majsoul-log-collector.git"
REPO_DIR=/opt/mlc/repo
if [[ ! -d "$REPO_DIR/.git" ]]; then
  log "cloning repo"
  git clone --depth 1 "$REPO_URL" "$REPO_DIR"
else
  log "updating repo"
  git -C "$REPO_DIR" fetch --depth 1 origin main
  git -C "$REPO_DIR" reset --hard origin/main
fi

# ---- 2c) VM-wide env so tools find the bucket -------------------------
install -m 0644 /dev/null /etc/profile.d/mlc.sh
cat > /etc/profile.d/mlc.sh <<EOF
export MLC_GCS_BUCKET=$BUCKET
export MLC_GCP_PROJECT=$PROJECT
export PYTHONPATH=$REPO_DIR
EOF

# ---- 3) Epsilon artifacts from GCS ------------------------------------
if ! done_once epsilon; then
  log "downloading Epsilon artifacts from gs://$BUCKET/artifacts/epsilon/"
  mkdir -p /opt/mlc/epsilon
  gcloud storage cp -r "gs://$BUCKET/artifacts/epsilon/*" /opt/mlc/epsilon/
  mkdir -p /opt/mlc/epsilon/data
  mark epsilon
fi

# ---- 4) Owner cookie from Secret Manager (refreshed each boot) --------
log "refreshing owner cookie from Secret Manager"
gcloud secrets versions access latest \
  --secret=epsilon-reviewer-owner-key \
  --project="$PROJECT" \
  > /opt/mlc/epsilon/owner.key
chmod 600 /opt/mlc/epsilon/owner.key

# ---- 5) systemd unit for the reviewer ---------------------------------
if ! done_once reviewer-unit; then
  log "installing reviewer systemd unit"
  JAVA_BIN=$(update-alternatives --list java | grep temurin-21 | head -1)
  cat > /etc/systemd/system/mlc-reviewer.service <<EOF
[Unit]
Description=Epsilon-Prism reviewer (local, 127.0.0.1:8080)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=/opt/mlc/epsilon
ExecStart=$JAVA_BIN -jar /opt/mlc/epsilon/reviewer.jar serve \\
  --host 127.0.0.1 --port 8080 \\
  --origin http://127.0.0.1:8080 \\
  --models /opt/mlc/epsilon/models/models.json \\
  --data-dir /opt/mlc/epsilon/data
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  mark reviewer-unit
fi

log "setup complete"
