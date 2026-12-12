#!/bin/bash
# Pull an Epsilon-Prism release from GitHub, extract the reviewer jar
# from the Windows installer, and upload the reviewer + models to GCS
# so the analyzer VM can bootstrap. Idempotent: re-running overwrites
# the GCS objects with the same content.
#
# Requires on the host: 7z (p7zip-full), gcloud (authenticated with GCS
# write permission), curl, sha256sum, unzip. Needs about 400 MB of
# scratch space.
#
# Usage:
#   scripts/upload_epsilon_artifacts.sh
#   VERSION=epsilon-prism-v770 scripts/upload_epsilon_artifacts.sh
#   MLC_GCS_BUCKET=mjsoul-auto-review-data MLC_GCP_PROJECT=... ./...

set -euo pipefail

VERSION="${VERSION:-epsilon-prism-v760}"
BUCKET="${MLC_GCS_BUCKET:-mjsoul-auto-review-data}"
PROJECT="${MLC_GCP_PROJECT:-mjsoul-auto-review}"
WORK="${WORK:-$(mktemp -d -t epsilon-upload-XXXXXX)}"
BASE="https://github.com/KoutaChan/Epsilon/releases/download/$VERSION"

echo "VERSION  = $VERSION"
echo "BUCKET   = $BUCKET"
echo "PROJECT  = $PROJECT"
echo "WORK     = $WORK"

cd "$WORK"

echo "--- fetching SHA256SUMS.txt"
curl -fsSL -o SHA256SUMS.txt "$BASE/SHA256SUMS.txt"
cat SHA256SUMS.txt

echo "--- fetching installer (~193 MB)"
curl -fsSL -o Epsilon-AI-Reviewer-Setup-win-x64.exe \
  "$BASE/Epsilon-AI-Reviewer-Setup-win-x64.exe"
grep 'Epsilon-AI-Reviewer-Setup-win-x64.exe$' SHA256SUMS.txt | sha256sum -c -

echo "--- extracting NSIS outer wrapper"
mkdir -p stage1 stage2
7z x Epsilon-AI-Reviewer-Setup-win-x64.exe -ostage1 -y >/dev/null
echo "--- extracting inner app-64.7z"
7z x 'stage1/$PLUGINSDIR/app-64.7z' -ostage2 -y >/dev/null

JAR=stage2/app/resources/engine/lib/epsilon-reviewer.jar
MODELS=stage2/app/resources/engine/models
test -f "$JAR"
test -f "$MODELS/models.json"

# Verify the jar's manifest is the reviewer, not the prism-cli jar.
MAIN_CLASS=$(unzip -p "$JAR" META-INF/MANIFEST.MF \
  | tr -d '\r' | grep '^Main-Class:' | awk '{print $2}')
if [[ "$MAIN_CLASS" != "com.epsilon.reviewer.Main" ]]; then
  echo "unexpected Main-Class: $MAIN_CLASS" >&2
  exit 1
fi
echo "--- jar verified ($MAIN_CLASS)"

echo "--- uploading to gs://$BUCKET/artifacts/epsilon/"
gcloud storage cp "$JAR" \
  "gs://$BUCKET/artifacts/epsilon/reviewer.jar" \
  --project="$PROJECT"
gcloud storage cp -r "$MODELS" \
  "gs://$BUCKET/artifacts/epsilon/" \
  --project="$PROJECT"

echo "--- final layout in GCS:"
gcloud storage ls -r "gs://$BUCKET/artifacts/epsilon/" --project="$PROJECT"
echo "--- done"
