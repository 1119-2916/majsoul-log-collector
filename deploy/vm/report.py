#!/usr/bin/env python3
"""Render decisions as board PNGs and POST them to Discord.

For each uuid passed with --uuid (or picked from the pending set):
  1. loads gs://<bucket>/decisions/{uuid}.jsonl + meta/{uuid}.json +
     epsilon/{uuid}.json.gz, and optionally
     gs://<bucket>/analysis/{uuid}.jsonl for problem-point analysis
  2. formats a Markdown game-header block (score, mode, paipu link)
     and posts it as a standalone Discord message
  3. for each flagged decision, rebuilds the board state via sim.py,
     draws it as a PNG via render.py (chosen in red, best in green),
     builds the per-decision analysis text (ukeire comparison tables
     from analysis/{uuid}.jsonl), and posts them together as one
     Discord message so the image and text stay adjacent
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
from actions import decode, round_label  # noqa: E402
from extract import _decisions_in_round  # noqa: E402
from analysis.dispatch import dispatch  # noqa: E402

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

# 分析結果のモジュール表示順と見出し
MODULE_DISPLAY_ORDER = [
    ("own_riichi",    "立直判断"),
    ("own_kan",       "暗槓判断"),
    ("own_added_kan", "加槓判断"),
    ("own_discard",   "打牌比較 (ダマのみ)"),
    ("opponent_ron",  "ロン/見逃し判断"),
    ("opponent_call", "鳴き判断"),
]
# 内訳表示に載せる最大タイル種別数 (超えたら "他 N 種")
BREAKDOWN_LIMIT = 6
# 1 モジュールあたりの比較行の最大数
COMPARISON_LIMIT = 4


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


def _load_analysis(uuid: str) -> dict[tuple[int, int, int], dict]:
    """Optional; returns {} if analysis/{uuid}.jsonl not yet present."""
    try:
        raw = gcs.download_bytes(f"analysis/{uuid}.jsonl")
    except Exception as e:  # noqa: BLE001
        log.info("  no analysis jsonl (yet): %s", e)
        return {}
    out: dict[tuple[int, int, int], dict] = {}
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        key = (row["round_index"], row["honba"], row["step_index"])
        out[key] = row
    return out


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
    import re
    m = re.search(r"([1-9][mps]|[ESWNPFC])(?:$|[^a-zA-Z])", label)
    return m.group(1) if m else None


def _game_label(meta: dict) -> str:
    """One-line game identifier shared by header and per-decision posts."""
    mode = MODE_LABELS.get(meta.get("mode_id"), f"mode{meta.get('mode_id')}")
    start = meta.get("start_time")
    date_label = ""
    if start:
        date_label = dt.datetime.fromtimestamp(start, JST).strftime(
            "%m/%d %H:%M")
    return f"🀄 {mode}  {date_label}".rstrip()


def format_game_header(meta: dict, decisions: list[dict]) -> str:
    rank = meta.get("my_rank")
    score = meta.get("my_score")
    rank_tag = RANK_EMOJI.get(rank, f"{rank}着" if rank else "?")
    score_str = f"{score:+,d}" if score is not None else "?"
    header = f"{_game_label(meta)} 開始  {rank_tag}  {score_str}"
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


def _format_breakdown(breakdown: list[dict]) -> str:
    """Render receive-tile breakdown. Trim beyond BREAKDOWN_LIMIT items."""
    if not breakdown:
        return "受け入れなし"
    shown = breakdown[:BREAKDOWN_LIMIT]
    parts = [f"{b['tile']}×{b['residual']}" for b in shown]
    if len(breakdown) > BREAKDOWN_LIMIT:
        parts.append(f"他{len(breakdown) - BREAKDOWN_LIMIT}種")
    return " ".join(parts)


def _format_own_discard(result: dict, chose_action_id: int) -> list[str]:
    if result.get("status") != "ok":
        return [f"  ({result.get('status', 'unknown')})"]
    comp = sorted(result.get("comparison", []),
                  key=lambda r: r.get("loss", 0.0))
    top = comp[:COMPARISON_LIMIT]
    # Make sure the actually-chosen row is shown even when its loss
    # rank is outside the top window.
    top_ids = {r["action_id"] for r in top}
    extra = None
    if chose_action_id not in top_ids:
        for r in comp:
            if r["action_id"] == chose_action_id:
                extra = r
                break
    rows = list(top)
    if extra is not None:
        rows.append(extra)

    def _row(r):
        if r.get("status") == "tile_not_in_hand":
            return f"  {r['tile']:>3}  (手牌になし)"
        marker = "←chose" if r["action_id"] == chose_action_id else ""
        return (f"  {r['tile']:>3}  "
                f"受入 {r['raw_ukeire']:>2}枚 "
                f"(実残 {r['effective_ukeire']:>2}枚)  "
                f"向聴→{r['shanten_after']}  "
                f"内訳: {_format_breakdown(r.get('breakdown', []))}  "
                f"{marker}").rstrip()

    return [_row(r) for r in rows]


def _format_decision_analysis(decision: dict, analysis_row: dict | None
                              ) -> str:
    header = (
        f"**{decision['round_label']} {decision['turn']}巡目**  "
        f"chose: {decision['chosen']['label']}  "
        f"best: {decision['best']['label']}  "
        f"(loss={decision['loss_delta']:.4f})"
    )
    modules = (analysis_row or {}).get("modules", {})
    if not modules:
        return header

    sections: list[str] = []
    for key, label in MODULE_DISPLAY_ORDER:
        if key not in modules:
            continue
        m = modules[key]
        status = m.get("status")
        if status == "ok" and key == "own_discard":
            lines = _format_own_discard(m, decision["chosen"]["action_id"])
            if lines:
                sections.append(f"[{label}]")
                sections.extend(lines)
        elif status == "not_implemented":
            sections.append(f"[{label}] 分析未実装")
        elif status == "error":
            sections.append(f"[{label}] エラー: {m.get('error', '')}")
        elif status == "ok":
            sections.append(f"[{label}] 分析完了 (表示未対応)")
    if not sections:
        return header
    body = "\n".join(sections)
    return f"{header}\n```\n{body}\n```"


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


def _truncate(content: str) -> str:
    """Trim content to Discord's text limit, with a visible ellipsis."""
    if len(content) <= DISCORD_CONTENT_LIMIT:
        return content
    return content[: DISCORD_CONTENT_LIMIT - 20] + "\n…(切り詰め)"


def process_game(uuid: str, webhook: str | None, dry_run: bool) -> None:
    meta = _load_meta(uuid)
    decisions = _load_decisions(uuid)
    analysis = _load_analysis(uuid)
    header_content = format_game_header(meta, decisions)
    log.info("  %s: %d decisions, header=%d chars, analysis_rows=%d",
             uuid, len(decisions), len(header_content), len(analysis))

    # Post 1: game header (text only)
    if dry_run:
        log.info("  dry-run: would post header (%d chars)",
                 len(header_content))
    else:
        assert webhook
        _post_with_files(webhook, _truncate(header_content), [])
        log.info("  posted header")

    if not decisions:
        return

    result = _load_epsilon(uuid)
    names = result["record"]["names"]
    nick = meta.get("my_nickname")
    if nick not in names:
        raise ValueError(
            f"{uuid}: meta nickname {nick!r} not in names {names!r}")
    my_seat = names.index(nick)

    # Post 2..N: one per decision, image + analysis text as content
    game_label = _game_label(meta)
    for i, d in enumerate(decisions, 1):
        png = _decision_image(result, names, my_seat, d)
        fname = (f"{uuid}_{i:02d}_{d['round_label']}_"
                 f"step{d['step_index']}.png")
        key = (d["round_index"], d["honba"], d["step_index"])
        content = _truncate(
            f"{game_label}\n{_format_decision_analysis(d, analysis.get(key))}")
        if dry_run:
            log.info("  dry-run: would post decision %d (%d chars, 1 image)",
                     i, len(content))
            log.info("    content preview:\n%s", content)
            continue
        assert webhook
        _post_with_files(webhook, content, [(fname, png)])
        log.info("  posted decision %d", i)


def process_decision_adhoc(uuid: str, round_idx: int, step_index: int,
                           webhook: str | None, dry_run: bool) -> None:
    """Analyze and post a single decision addressed by (uuid, round_idx, step).

    `round_idx` is the 0-based index into `result.rounds` (the list order
    the epsilon JSON serializes, same as scan output's "R{ri}"), not the
    in-game round number. Walks that single round's steps to locate the
    my-seat decision at `step_index`, runs the diagnose dispatch on the
    fly, and posts the image + analysis text as one Discord message. No
    game-header post is sent and nothing is written to decisions/ or
    analysis/.
    """
    meta = _load_meta(uuid)
    result = _load_epsilon(uuid)
    names = result["record"]["names"]
    nick = meta.get("my_nickname")
    if nick not in names:
        raise ValueError(
            f"{uuid}: meta nickname {nick!r} not in names {names!r}")
    my_seat = names.index(nick)

    rounds = result.get("rounds", [])
    if not (0 <= round_idx < len(rounds)):
        raise ValueError(
            f"{uuid}: round_idx {round_idx} out of range [0, {len(rounds)})")
    r = rounds[round_idx]
    hit = None
    for d in _decisions_in_round(r, my_seat):
        if d["step_index"] == step_index:
            hit = {
                "round_index": r["roundIndex"],
                "honba": r.get("honba", 0),
                "kyotaku": r.get("start", {}).get("kyotaku", 0),
                "round_label": round_label(r["roundIndex"], r.get("honba", 0)),
                **d,
            }
            break
    if hit is None:
        raise ValueError(
            f"{uuid}: no my-seat decision at round_idx={round_idx} "
            f"step_index={step_index}")
    list_idx = round_idx

    state = sim.state_before_step(result, list_idx, step_index)
    modules_result = dispatch(state, my_seat, hit)
    analysis_row = {
        "round_index": hit["round_index"],
        "honba": hit["honba"],
        "step_index": hit["step_index"],
        "seat": my_seat,
        "modules": modules_result,
    }

    png = _decision_image(result, names, my_seat, hit)
    fname = f"{uuid}_{hit['round_label']}_step{step_index}.png"
    content = _truncate(
        f"{_game_label(meta)}\n{_format_decision_analysis(hit, analysis_row)}")
    log.info("  %s step %d: %s → %s  loss=%.4f  content=%d chars",
             uuid, step_index, hit["chosen"]["label"], hit["best"]["label"],
             hit["loss_delta"], len(content))
    if dry_run:
        log.info("  dry-run: would post (1 image)")
        log.info("    content preview:\n%s", content)
        return
    assert webhook
    _post_with_files(webhook, content, [(fname, png)])
    log.info("  posted adhoc decision")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--uuid", action="append", default=[],
                   help="report only these uuids (repeatable)")
    p.add_argument("--round", dest="round_idx", type=int, default=None,
                   help="adhoc mode: 0-based index into result.rounds "
                        "(the \"R{N}\" in distribution scan output)")
    p.add_argument("--step", type=int, default=None,
                   help="adhoc mode: step_index inside that round")
    p.add_argument("--limit", type=int, default=20,
                   help="max uuids to report when --uuid not given")
    p.add_argument("--dry-run", action="store_true",
                   help="render PNGs without POSTing to Discord")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
    )

    if args.step is not None or args.round_idx is not None:
        if args.step is None or args.round_idx is None or len(args.uuid) != 1:
            p.error("adhoc mode needs --uuid X --round N --step M (all three)")
        webhook = None if args.dry_run else _secret(DISCORD_SECRET_NAME)
        process_decision_adhoc(args.uuid[0], args.round_idx, args.step,
                               webhook, args.dry_run)
        return 0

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
