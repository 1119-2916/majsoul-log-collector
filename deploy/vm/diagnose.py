#!/usr/bin/env python3
"""Analyze '乖離判断' for problems and write analysis/{uuid}.jsonl.

For each uuid that has gs://<bucket>/decisions/{uuid}.jsonl but no
gs://<bucket>/analysis/{uuid}.jsonl, this script:
  1. downloads decisions/{uuid}.jsonl + epsilon/{uuid}.json.gz + meta
  2. for each decision, rebuilds the state at that step via sim.py
  3. runs analysis.dispatch.dispatch which routes the decision through
     the relevant analysis modules (own_discard, own_riichi, ...).
     Each module adds its result under modules.<name>.
  4. uploads jsonl (uncompressed) to gs://<bucket>/analysis/{uuid}.jsonl

The data contract (per line):
  {uuid, round_index, honba, step_index, seat, modules: {...}}
Modules whose candidates kind-set did not match return nothing; stubs
return {"status": "not_implemented"}; the live module (own_discard)
returns {"status": "ok", "shanten_before": int, "comparison": [...]}.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import logging
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

from mlc import gcs  # noqa: E402
import sim  # noqa: E402
from analysis.dispatch import dispatch  # noqa: E402

log = logging.getLogger("mlc.diagnose")


def pending_uuids(limit: int) -> list[str]:
    done: set[str] = set()
    for name in gcs.list_prefix("analysis/"):
        if name.endswith(".jsonl"):
            done.add(name[len("analysis/"):-len(".jsonl")])
    have: set[str] = set()
    for name in gcs.list_prefix("decisions/"):
        if name.endswith(".jsonl"):
            have.add(name[len("decisions/"):-len(".jsonl")])
    return sorted(have - done)[:limit]


def _load_epsilon(uuid: str) -> dict:
    raw = gcs.download_bytes(f"epsilon/{uuid}.json.gz")
    data = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
    return json.loads(data)


def _load_decisions(uuid: str) -> list[dict]:
    raw = gcs.download_bytes(f"decisions/{uuid}.jsonl")
    return [json.loads(l) for l in raw.decode("utf-8").splitlines()
            if l.strip()]


def _find_round_index(result: dict, round_index: int, honba: int) -> int:
    for i, r in enumerate(result["rounds"]):
        if r["roundIndex"] == round_index and r["honba"] == honba:
            return i
    raise ValueError(f"round {round_index}.{honba} not found")


def process_one(uuid: str) -> int:
    log.info("  loading decisions + epsilon...")
    decisions = _load_decisions(uuid)
    if not decisions:
        log.info("  no decisions to analyze; writing empty analysis jsonl")
        gcs.upload_bytes(f"analysis/{uuid}.jsonl", b"",
                         content_type="application/x-ndjson")
        return 0
    result = _load_epsilon(uuid)
    my_seat = decisions[0]["seat"]

    buf = io.StringIO()
    emitted = 0
    for d in decisions:
        ri = _find_round_index(result, d["round_index"], d["honba"])
        state = sim.state_before_step(result, ri, d["step_index"])
        modules = dispatch(state, my_seat, d)
        buf.write(json.dumps({
            "uuid": uuid,
            "round_index": d["round_index"],
            "honba": d["honba"],
            "step_index": d["step_index"],
            "seat": my_seat,
            "modules": modules,
        }, ensure_ascii=False) + "\n")
        emitted += 1

    gcs.upload_bytes(
        f"analysis/{uuid}.jsonl", buf.getvalue().encode("utf-8"),
        content_type="application/x-ndjson",
    )
    return emitted


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--uuid", action="append", default=[],
                   help="analyze only these uuids (repeatable)")
    p.add_argument("--limit", type=int, default=20,
                   help="max uuids to process when --uuid not given")
    p.add_argument("--force", action="store_true",
                   help="process even if analysis/{uuid}.jsonl exists")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
    )

    if args.uuid:
        pending = list(args.uuid)
        if not args.force:
            existing = {
                name[len("analysis/"):-len(".jsonl")]
                for name in gcs.list_prefix("analysis/")
                if name.endswith(".jsonl")
            }
            pending = [u for u in pending if u not in existing]
        log.info("targeted: %d uuids", len(pending))
    else:
        pending = pending_uuids(args.limit)
        log.info("pending: %d uuids (limit=%d)", len(pending), args.limit)

    if not pending:
        log.info("nothing to do")
        return 0

    ok = failed = 0
    for i, uuid in enumerate(pending, 1):
        log.info("[%d/%d] %s", i, len(pending), uuid)
        try:
            n = process_one(uuid)
            ok += 1
            log.info("  analyzed decisions: %d", n)
        except Exception as e:
            log.exception("  failed: %s", e)
            failed += 1

    log.info("done: %d ok / %d failed", ok, failed)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
