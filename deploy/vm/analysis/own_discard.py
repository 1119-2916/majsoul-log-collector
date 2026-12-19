"""打牌 (ダマ) の受け入れ比較。

epsilon の candidates から kind=='discard' かつ riichi=False のものを
拾い、各候補について:
  - 捨てた後の 13 枚手牌の向聴数
  - 受け入れ枚数 (4 枚基準) と実残り枚数 (見え牌控除後)
  - 必要牌の内訳
を計算して返す。
"""
from __future__ import annotations

from sim import RoundState
from actions import decode
from .common import (
    collect_visible_counts,
    hand_to_bingpai,
    iter_bits,
    necessary_tiles,
    tile_name,
    tile_to_34,
)


def _hand_14(state: RoundState, my_seat: int) -> list[str] | None:
    """Return the 14-tile pre-discard hand (hand + draw), or None if the
    decision does not correspond to a post-draw state (e.g. opponent
    discard waiting for pon — not applicable here anyway)."""
    p = state.players[my_seat]
    tiles = list(p.hand)
    if p.draw is not None:
        tiles.append(p.draw)
    return tiles


def analyze(state: RoundState, my_seat: int, decision: dict) -> dict:
    hand14 = _hand_14(state, my_seat)
    if hand14 is None or len(hand14) < 2:
        return {"status": "error", "error": "no post-draw hand to analyze"}

    # 候補のうち、素の打牌 (立直でない) だけを拾う。
    # decisions.jsonl の candidates は {action_id, loss, kind, label} なので
    # tile と riichi フラグは action_id から再 decode する。
    cand_rows = []
    for c in decision["candidates"]:
        info = decode(c["action_id"])
        if info["kind"] != "discard":
            continue
        if info["riichi"]:
            continue
        cand_rows.append({
            "action_id": c["action_id"],
            "loss": c.get("loss", 0.0),
            "tile": info["tile"],
        })
    if not cand_rows:
        return {"status": "error",
                "error": "no non-riichi discard candidates in this step"}

    # 見え牌を一度だけ集計 (= my hand 14 + all rivers + all melds + dora).
    # own_discard の解析中、どの候補を切っても hand + draw の構成は同じで
    # 「視界に入っている牌」として同じカウントになる。
    visible = collect_visible_counts(state, extra_hand=hand14)

    comparison = []
    best_shanten = None
    for c in cand_rows:
        tile = c["tile"]
        idx = tile_to_34(tile)
        # 14 枚から 1 枚引いて 13 枚の bingpai.
        bingpai = hand_to_bingpai(hand14)
        if bingpai[idx] == 0:
            # 手牌に存在しない候補 (ツモ切り相当で draw == tile の時でも
            # hand_to_bingpai が draw を含んでいるので通常出現しない)
            comparison.append({
                "action_id": c["action_id"],
                "tile": tile,
                "loss": c["loss"],
                "status": "tile_not_in_hand",
            })
            continue
        bingpai[idx] -= 1

        rn, nt_bits = necessary_tiles(bingpai)
        shanten_after = rn - 1
        if best_shanten is None or shanten_after < best_shanten:
            best_shanten = shanten_after

        necessary = iter_bits(nt_bits)
        breakdown = []
        raw = 0
        effective = 0
        for n in necessary:
            residual = max(0, 4 - visible[n])
            raw += 4
            effective += residual
            breakdown.append({"tile": tile_name(n),
                              "residual": residual})

        comparison.append({
            "action_id": c["action_id"],
            "tile": tile,
            "loss": c["loss"],
            "raw_ukeire": raw,
            "effective_ukeire": effective,
            "shanten_after": shanten_after,
            "breakdown": breakdown,
        })

    return {
        "status": "ok",
        "shanten_before": best_shanten if best_shanten is not None else None,
        "comparison": comparison,
    }
