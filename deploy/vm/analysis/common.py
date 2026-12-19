"""共通ユーティリティ: xiangting 呼び出しと見え牌集計。

tile34 のインデックスは actions.TILE34 と同じ順
 (1-9m, 1-9p, 1-9s, E, S, W, N, P, F, C = 0..33)。
赤 5 (赤5m, 赤5p, 赤5s) は shanten 計算では通常の 5 として扱う。
"""
from __future__ import annotations

from typing import Iterable

from xiangting import PlayerCount, calculate_necessary_tiles

from sim import RoundState

# TILE34 index helpers
_SUITS_MAP = {"m": 0, "p": 9, "s": 18}
_HONOR_MAP = {"E": 27, "S": 28, "W": 29, "N": 30, "P": 31, "F": 32, "C": 33}
_NAMES_34 = [
    "1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m",
    "1p", "2p", "3p", "4p", "5p", "6p", "7p", "8p", "9p",
    "1s", "2s", "3s", "4s", "5s", "6s", "7s", "8s", "9s",
    "E", "S", "W", "N", "P", "F", "C",
]


def tile_to_34(tile: str) -> int:
    """'1m' or '赤5m' -> 0..33."""
    if tile.startswith("赤"):
        tile = "5" + tile[-1]
    if tile in _HONOR_MAP:
        return _HONOR_MAP[tile]
    rank = int(tile[0])
    suit = tile[1]
    return _SUITS_MAP[suit] + (rank - 1)


def tile_name(idx: int) -> str:
    return _NAMES_34[idx]


def hand_to_bingpai(tiles: Iterable[str]) -> list[int]:
    """Concealed hand (list of tile strings, incl. 赤5) -> 34-int counts."""
    out = [0] * 34
    for t in tiles:
        out[tile_to_34(t)] += 1
    return out


def meld_tile_count(meld: dict) -> int:
    """How many tiles the player owns inside a meld (for 'bingpai' sizing).

    chi/pon: 3 tiles owned (incl. the called one)
    daiminkan/ankan/kakan: 4 tiles owned
    Epsilon stores this as meld['tiles'] directly so we just use len().
    """
    return len(meld.get("tiles", []))


def collect_visible_counts(state: RoundState, extra_hand: Iterable[str] = ()
                           ) -> list[int]:
    """Count all tiles visible from my seat (34-length vector).

    What's visible:
      - every player's river entries (one tile each)
      - every player's melds (3 or 4 tiles each, incl. aka indicator)
      - every dora indicator in state.dora
      - optionally extra_hand (caller passes their own concealed + draw)

    This returns raw visible counts, not residual-in-wall counts. The
    caller computes residual = 4 - visible for each tile type.
    """
    visible = [0] * 34
    for p in state.players:
        for r in p.river:
            visible[tile_to_34(r["tile"])] += 1
        for m in p.melds:
            for t in m.get("tiles", []):
                visible[tile_to_34(t)] += 1
    for d in state.dora:
        visible[tile_to_34(d)] += 1
    for t in extra_hand:
        visible[tile_to_34(t)] += 1
    # Clamp at 4 (defensive; shouldn't exceed 4 in a legal state).
    for i in range(34):
        if visible[i] > 4:
            visible[i] = 4
    return visible


def necessary_tiles(bingpai: list[int]) -> tuple[int, int]:
    """(replacement_number, 34-bit flag of necessary tiles)."""
    rn, nt = calculate_necessary_tiles(bingpai, PlayerCount.FOUR).overall
    return rn, nt


def iter_bits(bitflag: int) -> list[int]:
    """Return sorted list of 34-tile indices whose bit is set."""
    return [i for i in range(34) if bitflag & (1 << i)]
