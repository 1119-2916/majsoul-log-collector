#!/usr/bin/env python3
"""Render decisions as board PNGs and POST them to Discord.

For each uuid passed with --uuid (or picked from the pending set):
  1. loads gs://<bucket>/decisions/{uuid}.jsonl + meta/{uuid}.json +
     epsilon/{uuid}.json.gz
  2. formats a Markdown game-header block (score, mode, paipu link)
  3. rebuilds the board state at each flagged decision via sim.py and
     draws it as a PNG via render.py (chosen tile in red, best in green)
  4. POSTs one Discord message per game, with the header text as content
     and the per-decision PNGs as file attachments
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import io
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
import sim  # noqa: E402
import render  # noqa: E402
from actions import decode  # noqa: E402

DISCORD_SECRET_NAME = "discord-webhook-url"
MODE_LABELS = {
    8: "金 東風", 9: "金 東南",
    11: "玉 東風", 12: "玉 東南",
    15: "王座 東風", 16: "王座 東南",
}
RANK_EMOJI = {1: "🥇", 2: "🥈", 3: "🥉", 4: "4着"}
DISCORD_CONTENT_LIMIT = 1900
JST = dt.timezone(dt.timedelta(hours=9))
log = logging.getLogger("mlc.report")


def _secret(name: str) -> str:
    from google.cloud import secretmanager
    project = os.environ["MLC_GCP_PROJECT"]
    client = secretmanager.SecretManagerServiceClient()
    path = f"projects/{project}/secrets/{name}/versions/latest"
    return client.access_secret_version(name=path).payload.data.decode().strip()


def _load_epsilon(uuid: str) -> dict:
    raw = gcs.download_bytes(f"epsilon/{uuid}.json.gz")
    data = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
    return json.loads(data)


def _load_meta(uuid: str) -> dict:
    return json.loads(gcs.download_bytes(f"meta/{uuid}.json"))


def _load_decisions(uuid: str) -> list[dict]:
    raw = gcs.download_bytes(f"decisions/{uuid}.jsonl")
    return [json.loads(l) for l in raw.decode("utf-8").splitlines() if l.strip()]


def _find_round_index(result: dict, round_index: int, honba: int) -> int:
    for i, r in enumerate(result["rounds"]):
        if r["roundIndex"] == round_index and r["honba"] == honba:
            return i
    raise ValueError(f"round {round_index}.{honba} not found")


def _decision_image(result: dict, names: list[str], my_seat: int,
                    d: dict) -> bytes:
    list_idx = _find_round_index(result, d["round_index"], d["honba"])
    step_idx = d["step_index"]
    state = sim.state_before_step(result, list_idx, step_idx)
    return render.render_png_bytes(
        state=state, my_seat=my_seat, names=names,
        chose_label=d["chosen"]["label"],
        best_label=d["best"]["label"],
        loss_delta=d["loss_delta"],
        chose_tile=_tile_from_label(d["chosen"]["label"]),
        best_tile=_tile_from_label(d["best"]["label"]),
        turn=d["turn"],
    )


def _tile_from_label(label: str) -> str | None:
    # labels from actions.decode include a tile for discard/pon/chi/kan.
    # Fast path: decode is deterministic and gives us the tile directly
    # via the step's chosen/best candidate, so we actually store it in
    # the jsonl. But the report jsonl we wrote only kept .label, so we
    # re-derive from the label text. Keep this robust and ignore any
    # label that doesn't carry a tile (ツモ和了 / ロン和了 / パス / 九種九牌).
    import re
    m = re.search(r"([1-9][mps]|[ESWNPFC])(?:$|[^a-zA-Z])", label)
    return m.group(1) if m else None


def format_game_header(meta: dict, decisions: list[dict]) -> str:
    mode = MODE_LABELS.get(meta.get("mode_id"), f"mode{meta.get('mode_id')}")
    rank = meta.get("my_rank")
    score = meta.get("my_score")
    rank_tag = RANK_EMOJI.get(rank, f"{rank}着" if rank else "?")
    start = meta.get("start_time")
    start_label = ""
    if start:
        start_label = dt.datetime.fromtimestamp(start, JST).strftime("%H:%M")
    score_str = f"{score:+,d}" if score is not None else "?"
    header = f"🀄 {mode}  {start_label} 開始  {rank_tag}  {score_str}"
    if not decisions:
        body = "乖離判断なし（threshold 未満）"
    else:
        lines = [f"乖離判断 {len(decisions)} 件:"]
        for i, d in enumerate(decisions, 1):
            lines.append(
                f"{i}. {d['round_label']} {d['turn']}巡目  "
                f"{d['chosen']['label']} → 推奨 {d['best']['label']}  "
                f"loss={d['loss_delta']:.4f}"
            )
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


def _post_with_files(webhook: str, content: str,
                     files: list[tuple[str, bytes]]) -> None:
    data = {"payload_json": json.dumps({"content": content})}
    multipart = {}
    for i, (name, blob) in enumerate(files):
        multipart[f"files[{i}]"] = (name, io.BytesIO(blob), "image/png")
    if multipart:
        r = requests.post(webhook, data=data, files=multipart, timeout=60)
    else:
        r = requests.post(webhook, json={"content": content}, timeout=30)
    r.raise_for_status()


def process_game(uuid: str, webhook: str | None, dry_run: bool) -> None:
    meta = _load_meta(uuid)
    decisions = _load_decisions(uuid)
    content = format_game_header(meta, decisions)
    log.info("  %s: %d decisions, content=%d chars",
             uuid, len(decisions), len(content))

    images: list[tuple[str, bytes]] = []
    if decisions:
        result = _load_epsilon(uuid)
        names = result["record"]["names"]
        nick = meta.get("my_nickname")
        if nick not in names:
            raise ValueError(
                f"{uuid}: meta nickname {nick!r} not in names {names!r}")
        my_seat = names.index(nick)
        for i, d in enumerate(decisions, 1):
            png = _decision_image(result, names, my_seat, d)
            fname = f"{uuid}_{i:02d}_{d['round_label']}_step{d['step_index']}.png"
            images.append((fname, png))

    if dry_run:
        log.info("  dry-run: would post %d-char content with %d images",
                 len(content), len(images))
        for name, blob in images:
            log.info("    attachment: %s (%d bytes)", name, len(blob))
        return

    assert webhook, "webhook URL required for live post"
    # Discord allows up to 10 attachments per message; we expect ≤ top_n=3
    # typically, but split defensively.
    batch = 10
    for start in range(0, max(1, len(images)), batch):
        chunk_images = images[start:start + batch]
        chunk_content = content if start == 0 else ""
        _post_with_files(webhook, chunk_content, chunk_images)
        log.info("  posted chunk with %d images", len(chunk_images))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--uuid", action="append", default=[],
                   help="report only these uuids (repeatable)")
    p.add_argument("--limit", type=int, default=20,
                   help="max uuids to report when --uuid not given")
    p.add_argument("--dry-run", action="store_true",
                   help="render PNGs without POSTing to Discord")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
    )

    pending = list(args.uuid) if args.uuid else pending_uuids(args.limit)
    if not pending:
        log.info("nothing to do")
        return 0
    log.info("reporting %d uuids", len(pending))

    webhook = None if args.dry_run else _secret(DISCORD_SECRET_NAME)
    ok = failed = 0
    for i, uuid in enumerate(pending, 1):
        log.info("[%d/%d] %s", i, len(pending), uuid)
        try:
            process_game(uuid, webhook, args.dry_run)
            ok += 1
        except Exception as e:
            log.exception("  failed: %s", e)
            failed += 1

    log.info("done: %d ok / %d failed", ok, failed)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
