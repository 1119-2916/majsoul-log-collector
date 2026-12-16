#!/usr/bin/env python3
"""Render decisions/{uuid}.jsonl as a Discord message and POST it.

For each uuid passed with --uuid (or picked from the pending set):
  1. loads gs://<bucket>/decisions/{uuid}.jsonl
  2. loads gs://<bucket>/meta/{uuid}.json for game-level context
  3. formats a Markdown block (game header + 乖離判断 bullet list)
  4. POSTs the concatenated block to the Discord webhook URL stored in
     the GCP Secret Manager secret `discord-webhook-url`

Treats each --uuid run as idempotent-ish: there is no 'already posted'
state yet, so re-running will post the same content again. A
`reported/{uuid}.marker` file in GCS will gate this later; v1 keeps it
simple so the daily flow can be observed end-to-end.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

from mlc import gcs  # noqa: E402

DISCORD_SECRET_NAME = "discord-webhook-url"
MODE_LABELS = {
    8: "金 東風", 9: "金 東南",
    11: "玉 東風", 12: "玉 東南",
    15: "王座 東風", 16: "王座 東南",
}
RANK_EMOJI = {1: "🥇", 2: "🥈", 3: "🥉", 4: "4着"}
DISCORD_CONTENT_LIMIT = 1900  # 2000 cap, leave margin
log = logging.getLogger("mlc.report")


def _secret(name: str) -> str:
    from google.cloud import secretmanager
    project = os.environ["MLC_GCP_PROJECT"]
    client = secretmanager.SecretManagerServiceClient()
    path = f"projects/{project}/secrets/{name}/versions/latest"
    return client.access_secret_version(name=path).payload.data.decode().strip()


def _load_meta(uuid: str) -> dict:
    return json.loads(gcs.download_bytes(f"meta/{uuid}.json"))


def _load_decisions(uuid: str) -> list[dict]:
    raw = gcs.download_bytes(f"decisions/{uuid}.jsonl")
    return [json.loads(l) for l in raw.decode("utf-8").splitlines() if l.strip()]


def format_game(meta: dict, decisions: list[dict]) -> str:
    uuid = meta["uuid"]
    mode = MODE_LABELS.get(meta.get("mode_id"), f"mode{meta.get('mode_id')}")
    rank = meta.get("my_rank")
    score = meta.get("my_score")
    rank_tag = RANK_EMOJI.get(rank, f"{rank}着" if rank else "?")
    start = meta.get("start_time")
    start_label = ""
    if start:
        start_label = dt.datetime.fromtimestamp(start).strftime("%H:%M")
    score_str = f"{score:+,d}" if score is not None else "?"
    header = f"🀄 {mode}  {start_label} 開始  {rank_tag}  {score_str}"

    if not decisions:
        body = "乖離判断なし（threshold 未満）"
    else:
        lines = [f"乖離判断 {len(decisions)} 件:"]
        for d in decisions:
            r = d["round_label"]
            t = d["turn"]
            chose = d["chosen"]["label"]
            best = d["best"]["label"]
            loss = d["loss_delta"]
            lines.append(f"- {r} {t}巡目  {chose} → 推奨 {best}  loss={loss:.4f}")
        body = "\n".join(lines)

    paipu = meta.get("paipu_url")
    footer = f"<{paipu}>" if paipu else ""
    parts = [header, body]
    if footer:
        parts.append(footer)
    return "\n".join(parts)


def pending_uuids(limit: int) -> list[str]:
    have = {name[len("decisions/"):-len(".jsonl")]
            for name in gcs.list_prefix("decisions/")
            if name.endswith(".jsonl")}
    return sorted(have)[:limit]


def _post(webhook: str, content: str) -> None:
    r = requests.post(webhook, json={"content": content}, timeout=15)
    r.raise_for_status()


def _chunk(blocks: list[str], limit: int = DISCORD_CONTENT_LIMIT) -> list[str]:
    out: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for b in blocks:
        bl = len(b)
        add = bl + (2 if cur else 0)
        if cur and cur_len + add > limit:
            out.append("\n\n".join(cur))
            cur = [b]
            cur_len = bl
        else:
            cur.append(b)
            cur_len += add
    if cur:
        out.append("\n\n".join(cur))
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--uuid", action="append", default=[],
                   help="report only these uuids (repeatable)")
    p.add_argument("--limit", type=int, default=20,
                   help="max uuids to report when --uuid not given")
    p.add_argument("--dry-run", action="store_true",
                   help="print formatted content instead of POSTing")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
    )

    pending = list(args.uuid) if args.uuid else pending_uuids(args.limit)
    if not pending:
        log.info("nothing to do")
        return 0
    log.info("reporting %d uuids", len(pending))

    blocks: list[str] = []
    today = dt.date.today().strftime("%Y-%m-%d")
    blocks.append(f"📅 {today} の対局解析（PlateUp!）")
    for uuid in pending:
        try:
            meta = _load_meta(uuid)
            decisions = _load_decisions(uuid)
            blocks.append(format_game(meta, decisions))
        except Exception as e:
            log.exception("  failed to format %s: %s", uuid, e)

    chunks = _chunk(blocks)
    if args.dry_run:
        for i, c in enumerate(chunks, 1):
            print(f"--- chunk {i}/{len(chunks)} ({len(c)} chars) ---")
            print(c)
        return 0

    webhook = _secret(DISCORD_SECRET_NAME)
    for i, c in enumerate(chunks, 1):
        log.info("posting chunk %d/%d (%d chars)", i, len(chunks), len(c))
        _post(webhook, c)
    log.info("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
