"""Decode Epsilon action_id into a human-readable label.

Section layout from KoutaChan/Epsilon source
(epsilon-mahjong/.../ActionSection.java). Total 373 codes; 4-player stops
at 372 (NUKI is 3P only, index 372 unused here).

  0-33    打 {tile}            (手出し, tenhou 34-tile index)
  34-67   打 {tile} (ツモ切り)
  68-70   打 赤5m/p/s
  71-73   打 赤5m/p/s (ツモ切り)
  74-136  チー 63 codes (suit m→p→s × start 0..6 × called position 0..2)
  137-154 チー 赤5 version 18 codes
  155-188 ポン {tile}             (code-155 = kind)
  189-191 ポン 赤5m/p/s
  192-225 大明槓 {tile}          (code-192 = kind)
  226-259 暗槓 {tile}            (code-226 = kind)
  260-293 加槓 {tile}            (code-260 = kind)
  294-327 立直 + 打 {tile}       (code-294 = kind)
  328-361 立直 + 打 {tile} (ツモ切り)
  362-364 立直 + 打 赤5m/p/s
  365-367 立直 + 打 赤5m/p/s (ツモ切り)
  368     ツモ和了
  369     ロン和了
  370     パス
  371     九種九牌
  372     北抜き (3P only)
"""
from __future__ import annotations

TILE34 = (
    "1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m",
    "1p", "2p", "3p", "4p", "5p", "6p", "7p", "8p", "9p",
    "1s", "2s", "3s", "4s", "5s", "6s", "7s", "8s", "9s",
    "E", "S", "W", "N", "P", "F", "C",
)
AKA_TILES = ("赤5m", "赤5p", "赤5s")


def decode(action_id: int, meta=None) -> dict:
    a = action_id
    if 0 <= a <= 33:
        t = TILE34[a]
        return {"kind": "discard", "tile": t, "riichi": False, "label": f"打 {t}"}
    if 34 <= a <= 67:
        t = TILE34[a - 34]
        return {"kind": "discard", "tile": t, "riichi": False,
                "label": f"打 {t} (ツモ切り)"}
    if 68 <= a <= 70:
        t = AKA_TILES[a - 68]
        return {"kind": "discard", "tile": t, "riichi": False, "label": f"打 {t}"}
    if 71 <= a <= 73:
        t = AKA_TILES[a - 71]
        return {"kind": "discard", "tile": t, "riichi": False,
                "label": f"打 {t} (ツモ切り)"}
    if 74 <= a <= 154:
        tiles = list(meta) if meta else []
        label = f"チー {''.join(tiles)}" if tiles else f"チー (action_{a})"
        return {"kind": "chi", "tile": tiles[1] if len(tiles) >= 2 else None,
                "riichi": False, "label": label}
    if 155 <= a <= 188:
        t = TILE34[a - 155]
        return {"kind": "pon", "tile": t, "riichi": False, "label": f"ポン {t}"}
    if 189 <= a <= 191:
        t = AKA_TILES[a - 189]
        return {"kind": "pon", "tile": t, "riichi": False, "label": f"ポン {t}"}
    if 192 <= a <= 225:
        t = TILE34[a - 192]
        return {"kind": "daiminkan", "tile": t, "riichi": False,
                "label": f"大明槓 {t}"}
    if 226 <= a <= 259:
        t = TILE34[a - 226]
        return {"kind": "ankan", "tile": t, "riichi": False, "label": f"暗槓 {t}"}
    if 260 <= a <= 293:
        t = TILE34[a - 260]
        return {"kind": "kakan", "tile": t, "riichi": False, "label": f"加槓 {t}"}
    if 294 <= a <= 327:
        t = TILE34[a - 294]
        return {"kind": "discard", "tile": t, "riichi": True,
                "label": f"立直 打 {t}"}
    if 328 <= a <= 361:
        t = TILE34[a - 328]
        return {"kind": "discard", "tile": t, "riichi": True,
                "label": f"立直 打 {t} (ツモ切り)"}
    if 362 <= a <= 364:
        t = AKA_TILES[a - 362]
        return {"kind": "discard", "tile": t, "riichi": True,
                "label": f"立直 打 {t}"}
    if 365 <= a <= 367:
        t = AKA_TILES[a - 365]
        return {"kind": "discard", "tile": t, "riichi": True,
                "label": f"立直 打 {t} (ツモ切り)"}
    if a == 368:
        return {"kind": "tsumo_agari", "tile": None, "riichi": False, "label": "ツモ和了"}
    if a == 369:
        return {"kind": "ron_agari", "tile": None, "riichi": False, "label": "ロン和了"}
    if a == 370:
        return {"kind": "pass", "tile": None, "riichi": False, "label": "パス"}
    if a == 371:
        return {"kind": "kyushu", "tile": None, "riichi": False, "label": "九種九牌"}
    if a == 372:
        return {"kind": "nuki", "tile": None, "riichi": False, "label": "北抜き"}
    return {"kind": "unknown", "tile": None, "riichi": False, "label": f"action_{a}"}


def round_label(round_index: int, honba: int) -> str:
    """0-indexed round → '東1-0', '南4-1' etc. 半荘 4+4+extra."""
    if round_index < 4:
        prefix, idx = "東", round_index + 1
    elif round_index < 8:
        prefix, idx = "南", round_index - 4 + 1
    elif round_index < 12:
        prefix, idx = "西", round_index - 8 + 1
    else:
        prefix, idx = "北", round_index - 12 + 1
    return f"{prefix}{idx}-{honba}"
