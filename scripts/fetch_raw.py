#!/usr/bin/env python3
"""Phase-1 driver: fetch raw .bin records for games in
data/games.jsonl that don't have one yet.

P0 doc rules: one login per run, at most 100 fetches per run, and an
interval between fetches (60 s — user decision 2026-12-09; see
mlc.majsoul.FETCH_INTERVAL_SEC). A full 100-fetch run therefore
takes ~100 minutes. Progress is kept in data/review_progress.json
(gitignored); raw records land in data/raw/ (gitignored, never
committed).

Usage: python3 scripts/fetch_raw.py [--limit 100] [--delay SEC]
Exit codes: 0 = run finished, 2 = run aborted (login failure or
connection drop; rerun to resume the remainder).
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mlc import config as config_mod  # noqa: E402
from mlc.majsoul import fetch_raw_batch  # noqa: E402

PROGRESS = ROOT / "data" / "review_progress.json"


def load_progress():
    if PROGRESS.exists():
        return json.loads(PROGRESS.read_text(encoding="utf-8"))
    return {"uuids": {}}


def save_progress(p):
    tmp = PROGRESS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(p, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, PROGRESS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--delay", type=float, default=None,
                    help="seconds between fetches (default: "
                         "mlc.majsoul.FETCH_INTERVAL_SEC = 60)")
    args = ap.parse_args()
    cfg = config_mod.load()
    uuids = []
    for line in (ROOT / "data" / "games.jsonl").read_text(
            encoding="utf-8").splitlines():
        if line.strip():
            uuids.append(json.loads(line)["uuid"])
    raw_dir = ROOT / "data" / "raw"
    missing = [u for u in uuids
               if not (raw_dir / f"{u}.bin").exists()]
    batch = missing[: args.limit]
    print(f"total={len(uuids)} missing={len(missing)} "
          f"this_run={len(batch)}", flush=True)
    if not batch:
        return 0
    progress = load_progress()
    progress["fetch_interval_sec"] = (
        args.delay if args.delay is not None else 60)
    save_progress(progress)

    def on_result(r):
        e = progress["uuids"].setdefault(r["uuid"], {})
        e["fetch_status"] = r["status"]
        e["fetch_at"] = int(time.time())
        if r.get("bytes") is not None:
            e["fetch_bytes"] = r["bytes"]
        if r.get("reason"):
            e["fetch_reason"] = r["reason"]
        save_progress(progress)
        extra = ""
        if r.get("bytes"):
            extra += f" ({r['bytes']}B)"
        if r.get("reason"):
            extra += f" [{r['reason']}]"
        print(f"{r['uuid']}: {r['status']}{extra}", flush=True)

    kw = {}
    if args.delay is not None:
        kw["delay"] = args.delay
    try:
        fetch_raw_batch(cfg, batch, on_result=on_result, **kw)
    except Exception as e:
        print(f"RUN ABORTED: {type(e).__name__}: {e}", flush=True)
        return 2
    done = sum(1 for u in uuids if (raw_dir / f"{u}.bin").exists())
    print(f"bins on disk: {done}/{len(uuids)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
