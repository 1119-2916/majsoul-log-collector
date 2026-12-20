"""Histogram of my-seat decision losses across the N most recent games.

For each of the N most recent games on GCS:
  1. downloads epsilon/{uuid}.json.gz + meta/{uuid}.json
  2. resolves my_seat from the meta's my_nickname
  3. collects loss_delta = chosen.loss - best.loss for every my-seat decision

Losses are binned at BUCKET_STEP (default 0.001) and drawn as a bar chart.
Values below MIN_LOSS are excluded from the plot (noisy near-best picks).

The PNG is written locally and, with --post, uploaded to Discord as one
message. CLI mirrors analyze.py / diagnose.py: no CLI args required for the
common case (``python distribution.py --post``).
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import logging
import os
import sys
from pathlib import Path

import datetime as dt

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import requests  # noqa: E402

JST = dt.timezone(dt.timedelta(hours=9))

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

from mlc import gcs  # noqa: E402
from extract import _decisions_in_round, _resolve_my_seat  # noqa: E402

DISCORD_SECRET_NAME = "discord-webhook-url"
BUCKET_STEP = 0.001
MIN_LOSS = 0.001
log = logging.getLogger("mlc.distribution")


def _secret(name: str) -> str:
    from google.cloud import secretmanager
    client = secretmanager.SecretManagerServiceClient()
    path = f"projects/{os.environ['MLC_GCP_PROJECT']}/secrets/{name}/versions/latest"
    return client.access_secret_version(name=path).payload.data.decode().strip()


def recent_uuids(limit: int) -> list[str]:
    """Return the N most recent UUIDs on GCS (prefix sort, descending)."""
    names = sorted(gcs.list_prefix("epsilon/"), reverse=True)
    uuids = [
        n[len("epsilon/"):-len(".json.gz")]
        for n in names
        if n.endswith(".json.gz")
    ]
    return uuids[:limit]


def _load_epsilon(uuid: str) -> dict:
    raw = gcs.download_bytes(f"epsilon/{uuid}.json.gz")
    data = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
    return json.loads(data)


def _load_meta(uuid: str) -> dict:
    return json.loads(gcs.download_bytes(f"meta/{uuid}.json"))


def collect_losses(uuid: str, nickname: str) -> list[float]:
    """All my-seat loss_delta values for one game (no threshold filter)."""
    result = _load_epsilon(uuid)
    my_seat = _resolve_my_seat(result, nickname)
    out: list[float] = []
    for r in result.get("rounds", []):
        for d in _decisions_in_round(r, my_seat):
            out.append(d["loss_delta"])
    return out


def plot_histogram(losses: list[float], out_path: Path, uuid_count: int) -> dict:
    arr = np.array(losses, dtype=float)
    total = len(arr)
    drawn = arr[arr >= MIN_LOSS]
    skipped = total - len(drawn)
    hi = float(drawn.max()) if drawn.size else MIN_LOSS * 2
    bins = np.arange(MIN_LOSS, hi + BUCKET_STEP, BUCKET_STEP)

    fig, ax = plt.subplots(figsize=(10, 4.5))
    weights = np.full_like(drawn, 100.0 / total) if total else None
    ax.hist(drawn, bins=bins, weights=weights,
            color="#7ea2d6", edgecolor="#3f5f8f", linewidth=0.3)
    ax.set_xlabel(f"loss (rank-utility units, bin width = {BUCKET_STEP})")
    ax.set_ylabel("share of all decisions (%)")
    ax.set_title(
        f"Recent {uuid_count} games: my-seat loss distribution "
        f"(total {total}, drawn {len(drawn)}, "
        f"omitted loss<{MIN_LOSS}: {skipped})"
    )
    ax.grid(True, axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(out_path, dpi=120)
    plt.close(fig)
    return {
        "total": total,
        "drawn": int(len(drawn)),
        "skipped": skipped,
        "max_loss": float(arr.max()) if arr.size else 0.0,
    }


def post_to_discord(webhook: str, png: Path, uuid_count: int, stats: dict,
                    date_range: str = "") -> None:
    date_line = f"集計対象: {date_range}\n" if date_range else ""
    content = (
        f"📊 直近 {uuid_count} 半荘の自席判断 loss 分布\n"
        f"{date_line}"
        f"総判断 {stats['total']} 件 / 描画 {stats['drawn']} 件 / "
        f"loss < {MIN_LOSS} の {stats['skipped']} 件は省略\n"
        f"最大 loss = {stats['max_loss']:.3f}"
    )
    with png.open("rb") as f:
        blob = f.read()
    data = {"payload_json": json.dumps({"content": content})}
    multipart = {"files[0]": (png.name, io.BytesIO(blob), "image/png")}
    r = requests.post(webhook, data=data, files=multipart, timeout=60)
    r.raise_for_status()


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=10,
                   help="最新 N 試合 (default 10)")
    p.add_argument("--nickname", default=None,
                   help="自席の nickname (省略時は各試合の meta.my_nickname を使う)")
    p.add_argument("--out", default=None,
                   help="PNG 出力先 (省略時は /tmp/mlc-distribution-{N}.png)")
    p.add_argument("--post", action="store_true",
                   help="Discord webhook に投稿")
    p.add_argument("--dry-run", action="store_true",
                   help="投稿せず PNG 出力のみ")
    args = p.parse_args()

    uuids = recent_uuids(args.limit)
    if not uuids:
        raise SystemExit("epsilon/*.json.gz が見つからない")
    log.info("collecting losses from %d games", len(uuids))

    all_losses: list[float] = []
    kept_uuids: list[str] = []
    start_times: list[int] = []
    for uuid in uuids:
        try:
            meta = _load_meta(uuid)
            nick = args.nickname or meta.get("my_nickname")
            if not nick:
                log.warning("  %s: no nickname (skipped)", uuid)
                continue
            losses = collect_losses(uuid, nick)
        except Exception as e:
            log.warning("  %s: skipped (%s)", uuid, e)
            continue
        log.info("  %s: %d my-seat decisions", uuid, len(losses))
        all_losses.extend(losses)
        kept_uuids.append(uuid)
        if meta.get("start_time"):
            start_times.append(meta["start_time"])

    date_range = ""
    if start_times:
        lo = dt.datetime.fromtimestamp(min(start_times), JST).strftime("%m/%d")
        hi = dt.datetime.fromtimestamp(max(start_times), JST).strftime("%m/%d")
        date_range = lo if lo == hi else f"{lo} 〜 {hi}"

    out_path = Path(args.out) if args.out else Path(f"/tmp/mlc-distribution-{args.limit}.png")
    stats = plot_histogram(all_losses, out_path, len(kept_uuids))
    log.info("wrote %s  total=%d drawn=%d skipped=%d max=%.4f",
             out_path, stats["total"], stats["drawn"],
             stats["skipped"], stats["max_loss"])

    if args.post and not args.dry_run:
        webhook = _secret(DISCORD_SECRET_NAME)
        post_to_discord(webhook, out_path, len(kept_uuids), stats, date_range)
        log.info("posted to Discord")
    elif args.dry_run:
        log.info("dry-run: not posting")


if __name__ == "__main__":
    main()
