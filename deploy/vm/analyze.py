#!/usr/bin/env python3
"""Run pending .bin through the local Epsilon reviewer and push results.

For each uuid that has gs://<bucket>/raw/{uuid}.bin but no
gs://<bucket>/epsilon/{uuid}.json.gz, this script:
  1. downloads the .bin from GCS
  2. POSTs it to /api/records (local reviewer on 127.0.0.1:8080)
  3. POSTs /api/analyses with the recordId
  4. polls /api/jobs/{jobId} every 2 s until the job is done
  5. GETs /api/results/{resultId}/download
  6. uploads the result to gs://<bucket>/epsilon/{uuid}.json.gz (gzipped)

The owner cookie is read from /opt/mlc/epsilon/owner.key. The GCS bucket
comes from MLC_GCS_BUCKET (set by startup.sh in /etc/environment).

Intended to be invoked by hand (while mlc-reviewer.service is running)
during Phase 2a/2b testing; a systemd oneshot wrapper will come later.
"""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from mlc import gcs  # noqa: E402

REVIEWER_URL = "http://127.0.0.1:8080"
OWNER_KEY_PATH = Path("/opt/mlc/epsilon/owner.key")
POLL_INTERVAL_SEC = 2.0
JOB_TIMEOUT_SEC = 15 * 60
MODEL_ID = "epsilon-prism"
MODEL_REVISION = "v760"

log = logging.getLogger("mlc.analyze")


def pending_uuids(limit: int) -> list[str]:
    raws: set[str] = set()
    for name in gcs.list_prefix("raw/"):
        if name.endswith(".bin"):
            raws.add(name[len("raw/"):-len(".bin")])
    done: set[str] = set()
    for name in gcs.list_prefix("epsilon/"):
        if name.endswith(".json.gz"):
            done.add(name[len("epsilon/"):-len(".json.gz")])
    return sorted(raws - done)[:limit]


def analyze_one(uuid: str, session: requests.Session) -> str:
    """Run one bin end-to-end. Return the Epsilon resultId on success."""
    bin_bytes = gcs.download_bytes(gcs.raw_path(uuid))

    r = session.post(
        f"{REVIEWER_URL}/api/records",
        data=bin_bytes,
        headers={"Content-Type": "application/octet-stream"},
        timeout=60,
    )
    r.raise_for_status()
    record = r.json()
    record_id = record["recordId"]
    log.info("  record recordId=%s source=%s names=%s",
             record_id, record.get("record", {}).get("source"),
             record.get("record", {}).get("names"))

    r = session.post(
        f"{REVIEWER_URL}/api/analyses",
        json={"recordId": record_id, "modelId": MODEL_ID, "revision": MODEL_REVISION},
        timeout=60,
    )
    r.raise_for_status()
    job_id = r.json()["jobId"]

    deadline = time.monotonic() + JOB_TIMEOUT_SEC
    while True:
        r = session.get(f"{REVIEWER_URL}/api/jobs/{job_id}", timeout=30)
        r.raise_for_status()
        job = r.json()
        status = job.get("status")
        if status == "completed":
            result_id = job["resultId"]
            break
        if status in ("failed", "cancelled"):
            raise RuntimeError(f"job {status}: {job}")
        if time.monotonic() > deadline:
            session.post(f"{REVIEWER_URL}/api/jobs/{job_id}/cancel", timeout=30)
            raise TimeoutError(f"job {job_id} exceeded {JOB_TIMEOUT_SEC}s")
        time.sleep(POLL_INTERVAL_SEC)

    r = session.get(
        f"{REVIEWER_URL}/api/results/{result_id}/download",
        timeout=120,
    )
    r.raise_for_status()
    body = r.content

    data = gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body
    json.loads(data)  # validate

    gcs.upload_bytes(
        gcs.epsilon_path(uuid),
        gzip.compress(data),
        content_type="application/json",
        content_encoding="gzip",
    )
    return result_id


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--limit", type=int, default=20,
                   help="max uuids to process this run (default 20)")
    p.add_argument("--uuid", action="append", default=[],
                   help="analyze only these uuids (repeatable); overrides pending discovery")
    p.add_argument("--dry-run", action="store_true",
                   help="print pending uuids without running Epsilon")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    if args.uuid:
        pending = args.uuid
        log.info("targeted: %d uuids", len(pending))
    else:
        pending = pending_uuids(args.limit)
        log.info("pending: %d uuids (limit=%d)", len(pending), args.limit)

    if args.dry_run:
        for u in pending:
            print(u)
        return 0

    if not pending:
        log.info("nothing to do")
        return 0

    if not OWNER_KEY_PATH.exists():
        log.error("owner key not found at %s", OWNER_KEY_PATH)
        return 2

    owner = OWNER_KEY_PATH.read_text().strip()
    session = requests.Session()
    session.cookies.set("epsilon_reviewer_owner", owner)

    ok = 0
    failed = 0
    for i, uuid in enumerate(pending, 1):
        log.info("[%d/%d] %s", i, len(pending), uuid)
        try:
            result_id = analyze_one(uuid, session)
            log.info("  ok (resultId=%s)", result_id)
            ok += 1
        except Exception as e:
            log.exception("  failed: %s", e)
            failed += 1

    log.info("done: %d ok / %d failed", ok, failed)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
