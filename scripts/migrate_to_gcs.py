#!/usr/bin/env python3
"""One-time migration: push existing data/games.jsonl + data/raw/*.bin to GCS.

Idempotent: a uuid already present at gs://<bucket>/meta/{uuid}.json
or gs://<bucket>/raw/{uuid}.bin is skipped, so re-running after new
games arrive only uploads the delta.

After Phase 1, new .bin files are pushed to GCS by fetch_slow.py in
line with each successful fetch, so this script is for the initial
backfill only.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mlc import gcs  # noqa: E402


GAMES_JSONL = ROOT / "data" / "games.jsonl"
RAW_DIR = ROOT / "data" / "raw"


def migrate_meta():
    uploaded = skipped = 0
    with GAMES_JSONL.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            uuid = rec["uuid"]
            if gcs.exists(gcs.meta_path(uuid)):
                skipped += 1
                continue
            gcs.upload_meta(uuid, rec)
            uploaded += 1
            if uploaded % 20 == 0:
                print(f"  meta: {uploaded} uploaded, {skipped} skipped")
    print(f"meta done: {uploaded} uploaded, {skipped} already present")


def migrate_raw():
    uploaded = skipped = 0
    bins = sorted(RAW_DIR.glob("*.bin"))
    for p in bins:
        uuid = p.stem
        if gcs.exists(gcs.raw_path(uuid)):
            skipped += 1
            continue
        gcs.upload_raw_file(uuid, p)
        uploaded += 1
        if uploaded % 10 == 0:
            print(f"  raw: {uploaded} uploaded, {skipped} skipped "
                  f"(of {len(bins)} on disk)")
    print(f"raw done: {uploaded} uploaded, {skipped} already present "
          f"(of {len(bins)} on disk)")


def main():
    if not GAMES_JSONL.exists():
        print(f"missing {GAMES_JSONL}", file=sys.stderr)
        return 1
    print(f"target bucket: gs://{gcs.bucket().name}")
    migrate_meta()
    migrate_raw()
    return 0


if __name__ == "__main__":
    sys.exit(main())
