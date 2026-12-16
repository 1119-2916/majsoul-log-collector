#!/usr/bin/env python3
"""Extract '乖離判断' from an Epsilon result and write decisions/{uuid}.jsonl.

For each uuid that has gs://<bucket>/epsilon/{uuid}.json.gz but no
gs://<bucket>/decisions/{uuid}.jsonl, this script:
  1. downloads the gzipped Epsilon result from GCS
  2. downloads meta/{uuid}.json to resolve my_nickname → my_seat
  3. finds my-seat decisions, computes loss_delta vs the best candidate
  4. keeps those with loss_delta ≥ threshold, up to top-N per 半荘
  5. uploads jsonl (uncompressed) to gs://<bucket>/decisions/{uuid}.jsonl

No LLM, no local DB. Threshold and top-N are CLI flags so the initial
values (0.015 / 3) can be re-calibrated once more games are analyzed.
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
from actions import decode, round_label  # noqa: E402

INITIAL_REMAINING_4P = 70
log = logging.getLogger("mlc.extract")


def pending_uuids(limit: int) -> list[str]:
    done: set[str] = set()
    for name in gcs.list_prefix("decisions/"):
        if name.endswith(".jsonl"):
            done.add(name[len("decisions/"):-len(".jsonl")])
    have: set[str] = set()
    for name in gcs.list_prefix("epsilon/"):
        if name.endswith(".json.gz"):
            have.add(name[len("epsilon/"):-len(".json.gz")])
    return sorted(have - done)[:limit]


def _load_epsilon(uuid: str) -> dict:
    raw = gcs.download_bytes(f"epsilon/{uuid}.json.gz")
    data = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
    return json.loads(data)


def _load_meta(uuid: str) -> dict:
    raw = gcs.download_bytes(f"meta/{uuid}.json")
    return json.loads(raw)


def _resolve_my_seat(result: dict, nickname: str) -> int:
    names = result["record"]["names"]
    if nickname not in names:
        raise ValueError(
            f"nickname {nickname!r} not in record.names {names!r}")
    return names.index(nickname)


def _candidate_entry(c, loss_fallback=0.0) -> dict:
    """candidates entry is [action_id, loss] or [action_id, loss, meta]."""
    aid = c[0]
    loss = c[1] if len(c) > 1 else loss_fallback
    meta = c[2] if len(c) > 2 else None
    info = decode(aid, meta)
    return {"action_id": aid, "loss": loss, "label": info["label"],
            "kind": info["kind"]}


def _decisions_in_round(r: dict, my_seat: int) -> list[dict]:
    remaining = r.get("start", {}).get("remaining", INITIAL_REMAINING_4P)
    out: list[dict] = []
    for si, s in enumerate(r["steps"]):
        delta = s.get("delta")
        if delta and "remaining" in delta:
            remaining = delta["remaining"]
        if "candidates" not in s or "chosen" not in s:
            continue
        if s.get("seat") != my_seat:
            continue
        cands = s["candidates"]
        idx = s["chosen"]
        if not (0 <= idx < len(cands)):
            continue
        chosen = _candidate_entry(cands[idx])
        best = _candidate_entry(cands[0])
        loss_delta = chosen["loss"] - best["loss"]
        turn = max(1, (INITIAL_REMAINING_4P - remaining) // 4 + 1)
        out.append({
            "step_index": si,
            "turn": turn,
            "remaining": remaining,
            "chosen": chosen,
            "best": best,
            "loss_delta": loss_delta,
            "candidates": [_candidate_entry(c) for c in cands],
        })
    return out


def extract_decisions(result: dict, my_seat: int, threshold: float,
                      top_n: int) -> list[dict]:
    rows: list[dict] = []
    for r in result["rounds"]:
        ri = r["roundIndex"]
        honba = r.get("honba", 0)
        kyotaku = r.get("start", {}).get("kyotaku", 0)
        rlabel = round_label(ri, honba)
        in_round = _decisions_in_round(r, my_seat)
        in_round = [d for d in in_round if d["loss_delta"] >= threshold]
        in_round.sort(key=lambda d: -d["loss_delta"])
        for d in in_round[:top_n]:
            rows.append({
                "round_index": ri,
                "honba": honba,
                "kyotaku": kyotaku,
                "round_label": rlabel,
                **d,
            })
    return rows


def write_decisions(uuid: str, my_seat: int, rows: list[dict]) -> None:
    buf = io.StringIO()
    for row in rows:
        buf.write(json.dumps(
            {"uuid": uuid, "seat": my_seat, **row},
            ensure_ascii=False) + "\n")
    gcs.upload_bytes(
        f"decisions/{uuid}.jsonl",
        buf.getvalue().encode("utf-8"),
        content_type="application/x-ndjson",
    )


def process_one(uuid: str, nickname: str, threshold: float,
                top_n: int) -> int:
    log.info("  loading epsilon result...")
    result = _load_epsilon(uuid)
    meta = _load_meta(uuid)
    nick = nickname or meta.get("my_nickname")
    if not nick:
        raise ValueError(f"{uuid}: no nickname given and meta has no my_nickname")
    my_seat = _resolve_my_seat(result, nick)
    log.info("  my_seat=%d (%s), rounds=%d",
             my_seat, nick, len(result["rounds"]))
    rows = extract_decisions(result, my_seat, threshold, top_n)
    log.info("  decisions kept: %d (threshold=%.4f, top_n=%d)",
             len(rows), threshold, top_n)
    write_decisions(uuid, my_seat, rows)
    return len(rows)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--uuid", action="append", default=[],
                   help="extract only these uuids (repeatable)")
    p.add_argument("--limit", type=int, default=20,
                   help="max uuids to process when --uuid not given")
    p.add_argument("--threshold", type=float, default=0.015,
                   help="loss_delta threshold (default 0.015)")
    p.add_argument("--top-n", type=int, default=3,
                   help="max decisions kept per 半荘 (default 3)")
    p.add_argument("--nickname", default=None,
                   help="override meta.my_nickname (rarely needed)")
    p.add_argument("--force", action="store_true",
                   help="process even if decisions/{uuid}.jsonl already exists")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
    )

    if args.uuid:
        pending = list(args.uuid)
        if not args.force:
            existing = {
                name[len("decisions/"):-len(".jsonl")]
                for name in gcs.list_prefix("decisions/")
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
            process_one(uuid, args.nickname, args.threshold, args.top_n)
            ok += 1
        except Exception as e:
            log.exception("  failed: %s", e)
            failed += 1

    log.info("done: %d ok / %d failed", ok, failed)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
