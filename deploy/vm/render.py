"""Render a mahjong board snapshot as a PNG that mimics a 雀卓.

Layout (1600 × 1780 = 1700 play + 80 footer):
  - 4 player zones around the edges, each rotated so the owner sits at
    their physical side of the table (self at bottom)
  - center panel with round / honba / kyotaku / dora / 4-player scores
    (rank + score + diff from the self player's score)
  - footer line with chose / best / loss values

Tile sprites (public domain) are bundled in deploy/vm/tile_assets/.
See docs/RENDER_SPEC.md for the full visual specification.
"""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# ---- geometry --------------------------------------------------------

CANVAS_W = 1600
CANVAS_H = 1780  # 1700 playing area + 80 footer
BG_FELT = (22, 85, 55)       # table felt
BG_PANEL = (240, 238, 228)
BG_FOOTER = (252, 252, 248)
COLOR_TEXT = (28, 28, 28)             # text on light panel / footer
COLOR_MUTED = (110, 110, 110)
COLOR_TEXT_FELT = (245, 245, 235)     # text on dark felt
COLOR_MUTED_FELT = (190, 200, 190)
COLOR_CHOSE = (210, 40, 40)
COLOR_BEST = (40, 160, 40)
COLOR_RIICHI = (255, 140, 200)        # on felt: brighter
COLOR_DEALER = (255, 200, 80)         # on felt: brighter
COLOR_DIFF_POS = (30, 130, 30)
COLOR_DIFF_NEG = (190, 30, 30)

HAND_SELF_W, HAND_SELF_H = 78, 104    # self: face-up (1.3x on top of prior 1.1x)
HAND_OTHER_W, HAND_OTHER_H = 32, 42   # others: tile backs
RIVER_W, RIVER_H = 72, 94             # river — focal area
MELD_W, MELD_H = 57, 77               # 1.1x
RIVER_COLS = 7                         # 雀魂 convention: 7 tiles per row

# Zone sizes (pre-rotation). `H` is "depth" (distance from table center
# to outer edge). `W` is "width" along the table edge.
TB_ZONE_W, TB_ZONE_H = 1600, 560      # top/bottom
FOOTER_H = 80
FOOTER_Y = CANVAS_H - FOOTER_H
PLAY_H = CANVAS_H - FOOTER_H                  # 1700
# LR zone's "W" (along-edge) must equal the vertical span between the
# two TB zones. Must be >= riichi-row width (RIVER_H + 6*(RIVER_W+1)).
LR_ZONE_W = PLAY_H - 2 * TB_ZONE_H            # 580
LR_ZONE_H = 480                               # depth; horizontal on canvas

CENTER_RECT = (LR_ZONE_H, TB_ZONE_H,
               CANVAS_W - LR_ZONE_H, PLAY_H - TB_ZONE_H)

ASSETS_DIR = Path(__file__).resolve().parent / "tile_assets"

# ---- fonts -----------------------------------------------------------

CJK_FONT_PATHS = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/mnt/c/Windows/Fonts/NotoSansJP-VF.ttf",
    "/home/tatsuya/code/ai_assist/.venv/lib/python3.12/site-packages/japanize_matplotlib/fonts/ipaexg.ttf",
)
LATIN_FONT_PATHS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def _find_font(paths):
    for p in paths:
        if Path(p).exists():
            return p
    return None


_FONT_CACHE: dict[tuple[int, bool], ImageFont.ImageFont] = {}


def _font(size: int, cjk: bool = True) -> ImageFont.ImageFont:
    key = (size, cjk)
    if key not in _FONT_CACHE:
        path = _find_font(CJK_FONT_PATHS if cjk else LATIN_FONT_PATHS) \
               or _find_font(LATIN_FONT_PATHS if cjk else CJK_FONT_PATHS)
        _FONT_CACHE[key] = ImageFont.truetype(path, size) if path \
            else ImageFont.load_default()
    return _FONT_CACHE[key]


# ---- tile loader -----------------------------------------------------

_TILE_RAW: dict[str, Image.Image] = {}
_TILE_SCALED: dict[tuple[str, int, int], Image.Image] = {}


def _load_raw() -> None:
    if _TILE_RAW:
        return
    for p in ASSETS_DIR.glob("*.png"):
        _TILE_RAW[p.stem] = Image.open(p).convert("RGBA")


def _tile(name: str, w: int, h: int) -> Image.Image:
    """Return tile sprite scaled to (w, h). `name` is '1m', '5pr', 'E',
    'P', or '_back' / '_front' / '_blank'.

    Face tiles (everything except the back/front/blank base) are
    composited on top of the ivory `_front` base, inset with a margin
    so the character has breathing room and reads as "a mark on the
    tile" rather than "a mark that fills the tile"."""
    _load_raw()
    if name not in _TILE_RAW:
        name = "_blank"
    key = (name, w, h)
    if key not in _TILE_SCALED:
        if name in ("_back", "_front", "_blank"):
            sprite = _TILE_RAW[name].resize((w, h), Image.Resampling.LANCZOS)
        else:
            base = _TILE_RAW["_front"].resize((w, h), Image.Resampling.LANCZOS).copy()
            inset_x = max(3, w // 6)
            inset_y = max(4, h // 7)
            fw = max(1, w - inset_x * 2)
            fh = max(1, h - inset_y * 2)
            face = _TILE_RAW[name].resize((fw, fh), Image.Resampling.LANCZOS)
            base.paste(face, (inset_x, inset_y), face)
            sprite = base
        _TILE_SCALED[key] = sprite
    return _TILE_SCALED[key]


def _tile_label_to_sprite(label: str) -> str:
    """Epsilon tile label to sprite name. Handles aka (e.g. '5mr')."""
    if not label:
        return "_blank"
    if label.endswith("r") and len(label) == 3 and label[1] in "mps":
        return label  # '5mr' / '5pr' / '5sr' — direct sprite
    return label


# ---- primitives ------------------------------------------------------

def _paste_tile(canvas: Image.Image, sprite: Image.Image, x: int, y: int,
                *, border: tuple | None = None, border_w: int = 6,
                called: bool = False) -> None:
    canvas.paste(sprite, (x, y), sprite)
    draw = ImageDraw.Draw(canvas)
    w, h = sprite.size
    if called:
        draw.rectangle([x, y, x + w - 1, y + h - 1],
                       outline=(140, 140, 140), width=1)
    if border:
        draw.rectangle([x - border_w, y - border_w,
                        x + w + border_w, y + h + border_w],
                       outline=border, width=border_w)


def _dim(sprite: Image.Image, alpha_mul: float = 0.94) -> Image.Image:
    img = sprite.copy()
    r, g, b, a = img.split()
    a = a.point(lambda v: int(v * alpha_mul))
    img.putalpha(a)
    return img


def _row_of_tiles(zone: Image.Image, tiles: list[str], x0: int, y0: int,
                  tile_w: int, tile_h: int, *,
                  gap: int = 1, backs: bool = False,
                  called_flags: list[bool] | None = None,
                  highlight: dict[int, tuple] | None = None,
                  border_w: int = 6) -> int:
    """Paste all tiles first, then draw borders on top. If the border
    is drawn alongside each paste, the next tile's paste overlaps the
    previous tile's right-edge border."""
    x = x0
    positions: list[tuple[int, int, int, int]] = []
    for i, t in enumerate(tiles):
        sprite_name = "_back" if backs else _tile_label_to_sprite(t)
        sprite = _tile(sprite_name, tile_w, tile_h)
        called = bool(called_flags and i < len(called_flags) and called_flags[i])
        _paste_tile(zone, sprite, x, y0, called=called)
        positions.append((x, y0, tile_w, tile_h))
        x += tile_w + gap
    if highlight:
        d = ImageDraw.Draw(zone)
        for i, color in highlight.items():
            if 0 <= i < len(positions):
                px, py, pw, ph = positions[i]
                d.rectangle([px - border_w, py - border_w,
                             px + pw + border_w, py + ph + border_w],
                            outline=color, width=border_w)
    return x


# ---- zone (per-player) -----------------------------------------------

def _river_tiles(river: list) -> tuple[list[str], list[bool], list[bool]]:
    tiles, called, riichi = [], [], []
    for r in river:
        tiles.append(r.get("tile", "?"))
        called.append(bool(r.get("called")))
        riichi.append(bool(r.get("riichi")))
    return tiles, called, riichi


def _meld_tiles(meld: dict) -> list[str]:
    tiles = meld.get("tiles") or meld.get("hand") or []
    return [str(t) for t in tiles]


def _draw_river_grid(zone: Image.Image, river_entries: list,
                     x0: int, y0: int, cols: int = RIVER_COLS) -> None:
    """Row-by-row river layout. The riichi declaration tile is laid
    sideways with its face rotated with it. Tsumogiri tiles are
    rendered dim. Tiles marked `called` were taken by another player
    and no longer sit in the river — they are skipped here and drawn
    in the caller's meld area instead. Row breaks are count-based
    (one row = `cols` tiles) so a riichi tile does not force a shorter
    row."""
    row = 0
    col_count = 0
    cursor_x = 0
    for r in river_entries:
        if r.get("called"):
            continue  # moved to caller's meld
        tile = r.get("tile", "?")
        is_riichi = bool(r.get("riichi"))
        is_tsumogiri = bool(r.get("tsumogiri"))
        if col_count >= cols:
            row += 1
            col_count = 0
            cursor_x = 0
        if is_riichi:
            # load upright, then rotate 90° so the face rotates too
            upright = _tile(_tile_label_to_sprite(tile), RIVER_W, RIVER_H)
            sprite = upright.rotate(90, expand=True)
            tw, th = RIVER_H, RIVER_W
            y_offset = (RIVER_H - RIVER_W) // 2
        else:
            sprite = _tile(_tile_label_to_sprite(tile), RIVER_W, RIVER_H)
            tw, th = RIVER_W, RIVER_H
            y_offset = 0
        x = x0 + cursor_x
        y = y0 + row * (RIVER_H + 1) + y_offset
        if is_tsumogiri:
            sprite = _dim(sprite)
        _paste_tile(zone, sprite, x, y)
        cursor_x += tw + 1
        col_count += 1


def _meld_display_width(meld: dict) -> int:
    """Horizontal width in pixels when rendered by _draw_one_meld."""
    tiles = _meld_tiles(meld)
    n = len(tiles)
    if meld.get("type") == "ANKAN":
        return n * MELD_W + (n - 1)
    # one tile is rotated sideways (MELD_H wide), rest are upright
    return (n - 1) * (MELD_W + 1) + MELD_H


def _estimate_melds_width(melds: list[dict]) -> int:
    if not melds:
        return 0
    return sum(_meld_display_width(m) for m in melds) + 10 * (len(melds) - 1)


def _draw_melds(zone: Image.Image, melds: list[dict],
                x0: int, y0: int, owner_seat: int) -> int:
    """Draw all of owner's melds. Returns the right edge of the final
    meld. `y0` is the vertical slot where upright tiles rest; rotated
    (called) tiles sit on the same baseline (their bottom aligns with
    `y0 + MELD_H`)."""
    x = x0
    for meld in melds:
        x = _draw_one_meld(zone, meld, x, y0, owner_seat) + 10
    return x


def _called_position(mtype: str, tiles: list, from_seat: int,
                     owner_seat: int) -> int | None:
    """Index within `tiles` where the called tile should be rotated.
    None = no rotation (ankan)."""
    if mtype == "ANKAN":
        return None
    if mtype == "CHI":
        # chi only legal from kamicha; called always leftmost
        return 0
    rel = (from_seat - owner_seat) % 4
    n = len(tiles)
    if rel == 3:          # kamicha → left
        return 0
    if rel == 2:          # toimen → middle (pon/daiminkan)
        return n // 2
    return n - 1          # shimocha → right


def _draw_one_meld(zone: Image.Image, meld: dict, x0: int, y0: int,
                   owner_seat: int) -> int:
    mtype = meld.get("type", "")
    tiles = _meld_tiles(meld)
    called_idx = meld.get("calledIndex", 0)
    added_idx = meld.get("addedIndex", -1)
    from_seat = meld.get("from", owner_seat)

    disp_idx = _called_position(mtype, tiles, from_seat, owner_seat)
    base_y = y0 + (MELD_H - MELD_W) // 2  # baseline for upright tiles

    x = x0
    # Build per-position tile list. For CHI we also reorder so called tile sits
    # at the displayed position rather than at tiles[calledIndex].
    display_order = list(tiles)
    if mtype == "CHI" and disp_idx is not None:
        if called_idx < len(display_order):
            called_tile = display_order.pop(called_idx)
            display_order.insert(disp_idx, called_tile)
    elif mtype in ("PON", "DAIMINKAN", "KAKAN") and disp_idx is not None:
        # move called tile to disp_idx in display_order
        # (original tiles order is as-is; for KAKAN the added tile goes on top
        # of the rotated called tile separately)
        pool = [t for i, t in enumerate(tiles)
                if i != called_idx and (mtype != "KAKAN" or i != added_idx)]
        called_tile = tiles[called_idx]
        display_order = pool[:]
        display_order.insert(disp_idx, called_tile)

    for i, tile in enumerate(display_order):
        is_back = (mtype == "ANKAN" and i in (1, 2))
        name = "_back" if is_back else _tile_label_to_sprite(tile)
        if i == disp_idx:
            # rotated sideways — rotate the actual sprite so the face
            # orients with the tile (not just its bounding box)
            upright = _tile(name, MELD_W, MELD_H)
            sprite = upright.rotate(90, expand=True)
            # bottom-align with upright neighbors
            top_y = y0 + MELD_H - MELD_W
            _paste_tile(zone, sprite, x, top_y)
            x += MELD_H + 1
        else:
            sprite = _tile(name, MELD_W, MELD_H)
            _paste_tile(zone, sprite, x, y0)
            x += MELD_W + 1

    # KAKAN: stack the added tile above the rotated called tile
    if mtype == "KAKAN" and disp_idx is not None and 0 <= added_idx < len(tiles):
        added_tile = tiles[added_idx]
        name = _tile_label_to_sprite(added_tile)
        upright = _tile(name, MELD_W, MELD_H)
        sprite = upright.rotate(90, expand=True)
        sideways_x = x0 + disp_idx * (MELD_W + 1)
        top_y = y0 + MELD_H - MELD_W - MELD_W - 1
        _paste_tile(zone, sprite, sideways_x, top_y)

    return x


def _render_zone(player, name: str, seat: int, is_self: bool,
                 is_dealer: bool, chose_tile: str | None,
                 best_tile: str | None,
                 chose_is_mine: bool, best_is_mine: bool,
                 zone_w: int, zone_h: int) -> Image.Image:
    """Render one player's strip, with hand at the bottom edge (= outer
    edge after rotation) and river near the top (= inner edge)."""
    zone = Image.new("RGBA", (zone_w, zone_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(zone)
    f_name = _font(26)
    f_small = _font(20)

    hw, hh = (HAND_SELF_W, HAND_SELF_H) if is_self \
        else (HAND_OTHER_W, HAND_OTHER_H)

    # vertical slots inside the zone (top → bottom):
    #   [river (RIVER_COLS × up to 3 rows)]
    #   [melds row]
    #   [name / tags]
    #   [hand]
    river_cols = RIVER_COLS
    river_rows_max = 3
    river_h_max = river_rows_max * (RIVER_H + 1)
    meld_h_slot = MELD_H + 6
    hand_h = hh
    name_h = 32
    pad = 10

    # anchor hand to bottom; stack upward from there
    hand_y = zone_h - pad - hand_h
    name_y = hand_y - 6 - name_h
    meld_y = name_y - 4 - meld_h_slot if player.melds else name_y
    river_y = pad
    if river_y + river_h_max > meld_y - 6:
        river_y = max(pad, meld_y - 6 - river_h_max)

    # ---- river (centered horizontally within the zone) ---------------
    river_grid_w = river_cols * (RIVER_W + 1) - 1
    river_x = max(pad, (zone_w - river_grid_w) // 2)
    _draw_river_grid(zone, player.river, river_x, river_y, cols=river_cols)

    # Anchor the name + melds cluster near ~1/4 of the zone width so
    # they sit closer to the table center instead of the screen edge.
    # For a TB zone (1600 wide), anchor ≈ x=400, which maps to canvas
    # x=400 for self and x=1200 for toimen (symmetric 1/4 positions).
    anchor_x = zone_w // 4

    # ---- name / tags (bright text to read on felt) -------------------
    tag_text = name
    name_core_w = int(draw.textlength(tag_text, font=f_name))
    extra_w = (42 if is_dealer else 0) + (60 if player.riichi else 0)
    name_block_w = name_core_w + 10 + extra_w
    name_x = max(pad, anchor_x - name_block_w // 2)
    draw.text((name_x, name_y + 2), tag_text,
              font=f_name, fill=COLOR_TEXT_FELT)
    tag_x = name_x + name_core_w + 10
    if is_dealer:
        draw.text((tag_x, name_y + 6), "親", font=f_small, fill=COLOR_DEALER)
        tag_x += 32
    if player.riichi:
        draw.text((tag_x, name_y + 6), "立直",
                  font=f_small, fill=COLOR_RIICHI)

    # ---- melds (anchored to the 1/4 position above the name) ---------
    if player.melds:
        meld_total_w = _estimate_melds_width(player.melds)
        meld_x = max(pad, anchor_x - meld_total_w // 2)
        _draw_melds(zone, player.melds, meld_x, meld_y, seat)

    # ---- hand --------------------------------------------------------
    hand_tiles = list(player.hand)
    if is_self:
        n_hand = len(hand_tiles)
        total_w = n_hand * (hw + 2)
        draw_tile = player.draw
        if draw_tile:
            total_w += 22 + hw
        hand_x = (zone_w - total_w) // 2
        highlights: dict[int, tuple] = {}
        if chose_is_mine and chose_tile:
            for i, t in enumerate(hand_tiles):
                if _tile_label_to_sprite(t) == _tile_label_to_sprite(chose_tile):
                    highlights[i] = COLOR_CHOSE
                    break
        if best_is_mine and best_tile and best_tile != chose_tile:
            for i, t in enumerate(hand_tiles):
                if _tile_label_to_sprite(t) == _tile_label_to_sprite(best_tile):
                    if i not in highlights:
                        highlights[i] = COLOR_BEST
                        break
        cursor = _row_of_tiles(zone, hand_tiles, hand_x, hand_y,
                               hw, hh, gap=2, highlight=highlights)
        if draw_tile:
            cursor += 20
            draw.line([(cursor - 10, hand_y + 4),
                       (cursor - 10, hand_y + hh - 4)],
                      fill=(100, 100, 100), width=2)
            db = None
            if chose_is_mine and chose_tile and \
                    _tile_label_to_sprite(draw_tile) == _tile_label_to_sprite(chose_tile):
                db = COLOR_CHOSE
            elif best_is_mine and best_tile and \
                    _tile_label_to_sprite(draw_tile) == _tile_label_to_sprite(best_tile):
                db = COLOR_BEST
            sprite = _tile(_tile_label_to_sprite(draw_tile), hw, hh)
            _paste_tile(zone, sprite, cursor, hand_y, border=db)
    else:
        n = len(hand_tiles) + (1 if player.draw else 0)
        total_w = n * (hw + 1)
        hand_x = (zone_w - total_w) // 2
        for i in range(n):
            sprite = _tile("_back", hw, hh)
            _paste_tile(zone, sprite, hand_x + i * (hw + 1), hand_y)

    return zone


# ---- center panel ----------------------------------------------------

ROUND_WIND = ("東", "南", "西", "北")
SEAT_WIND = ("東", "南", "西", "北")


def _round_label_jp(round_index: int, honba: int) -> str:
    g = round_index // 4
    k = (round_index % 4) + 1
    return f"{ROUND_WIND[g]}{k} 局 {honba} 本場"


def _draw_center(canvas: Image.Image, state, names: list[str],
                 my_seat: int, turn: int) -> None:
    left, top, right, bottom = CENTER_RECT
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle([left, top, right, bottom],
                           radius=16, fill=BG_PANEL,
                           outline=(180, 180, 180), width=2)

    f_round = _font(36)
    f_score = _font(32)
    f_diff = _font(26)
    f_small = _font(24)

    # round / honba
    rl = _round_label_jp(state.round_index, state.honba)
    draw.text((left + 28, top + 24), rl, font=f_round, fill=COLOR_TEXT)
    # kyotaku / wall / turn
    sub = f"{turn}巡目  牌山{state.remaining}  供託{state.kyotaku}"
    draw.text((left + 28, top + 76), sub, font=f_small, fill=COLOR_MUTED)

    # dora indicator(s)
    dora_x = left + 28
    dora_y = top + 128
    draw.text((dora_x, dora_y + 12), "ドラ:", font=f_small, fill=COLOR_TEXT)
    for i, dt in enumerate(state.dora):
        sprite = _tile(_tile_label_to_sprite(dt), 52, 70)
        _paste_tile(canvas, sprite,
                    dora_x + 84 + i * 58, dora_y,
                    border=(230, 180, 40), border_w=3)

    # scores table — rank order: top (rank 1) to bottom (rank 4)
    # Diff shown is relative to the self player (PlateUp!), so self = +0.
    ranked = sorted(range(4), key=lambda s: -state.players[s].score)
    rank_digits = ("①", "②", "③", "④")
    tbl_y = top + 230
    row_h = 62
    self_score = state.players[my_seat].score
    for r_idx, s in enumerate(ranked):
        y = tbl_y + r_idx * row_h
        p = state.players[s]
        diff = p.score - self_score
        prefix = rank_digits[r_idx]
        tag_me = "（自分）" if s == my_seat else ""
        tag_dealer = "・親" if s == state.dealer else ""
        tag_riichi = "・立直" if p.riichi else ""
        line = f"{prefix} {names[s]}{tag_dealer}{tag_me}{tag_riichi}"
        draw.text((left + 28, y + 4), line, font=f_small, fill=COLOR_TEXT)
        score_str = f"{p.score:,}"
        sw = int(draw.textlength(score_str, font=f_score))
        draw.text((right - 28 - sw - 140, y), score_str,
                  font=f_score, fill=COLOR_TEXT)
        diff_col = COLOR_DIFF_POS if diff > 0 else (
            COLOR_DIFF_NEG if diff < 0 else COLOR_MUTED)
        diff_str = f"{diff:+,}"
        dw = int(draw.textlength(diff_str, font=f_diff))
        draw.text((right - 28 - dw, y + 4), diff_str,
                  font=f_diff, fill=diff_col)


# ---- footer ---------------------------------------------------------

def _draw_footer(canvas: Image.Image, chose_label: str, best_label: str,
                 loss_delta: float) -> None:
    draw = ImageDraw.Draw(canvas)
    f = _font(20)
    draw.rectangle([0, FOOTER_Y, CANVAS_W, CANVAS_H],
                   fill=BG_FOOTER, outline=(200, 200, 200))
    y = FOOTER_Y + 14
    x = 24
    draw.text((x, y), "選択:", font=f, fill=COLOR_TEXT)
    x += int(draw.textlength("選択: ", font=f))
    draw.text((x, y), chose_label, font=f, fill=COLOR_CHOSE)
    x += int(draw.textlength(chose_label + "  ", font=f))
    draw.text((x, y), "推奨:", font=f, fill=COLOR_TEXT)
    x += int(draw.textlength("推奨: ", font=f))
    draw.text((x, y), best_label, font=f, fill=COLOR_BEST)
    x += int(draw.textlength(best_label + "    ", font=f))
    draw.text((x, y), f"loss={loss_delta:.4f}",
              font=f, fill=COLOR_TEXT)


# ---- compositor ------------------------------------------------------

def _relative(seat: int, my_seat: int) -> str:
    rel = (seat - my_seat) % 4
    return ("self", "shimo", "toi", "kami")[rel]


def render_decision(*, state, my_seat: int, names: list[str],
                    chose_label: str, best_label: str, loss_delta: float,
                    chose_tile: str | None, best_tile: str | None,
                    turn: int) -> Image.Image:
    canvas = Image.new("RGB", (CANVAS_W, CANVAS_H), BG_FELT)

    for seat in range(4):
        rel = _relative(seat, my_seat)
        is_self = (rel == "self")
        if rel in ("self", "toi"):
            zone_w, zone_h = TB_ZONE_W, TB_ZONE_H
        else:
            zone_w, zone_h = LR_ZONE_W, LR_ZONE_H

        zone = _render_zone(
            state.players[seat], names[seat], seat,
            is_self=is_self, is_dealer=(seat == state.dealer),
            chose_tile=chose_tile, best_tile=best_tile,
            chose_is_mine=is_self, best_is_mine=is_self,
            zone_w=zone_w, zone_h=zone_h,
        )

        if rel == "self":
            canvas.paste(zone, (0, PLAY_H - TB_ZONE_H), zone)
        elif rel == "toi":
            rotated = zone.rotate(180, expand=True)
            canvas.paste(rotated, (0, 0), rotated)
        elif rel == "shimo":
            rotated = zone.rotate(90, expand=True)  # CCW: LR_W×LR_H → LR_H×LR_W
            canvas.paste(rotated, (CANVAS_W - LR_ZONE_H, TB_ZONE_H), rotated)
        else:  # kami
            rotated = zone.rotate(-90, expand=True)  # CW
            canvas.paste(rotated, (0, TB_ZONE_H), rotated)

    _draw_center(canvas, state, names, my_seat, turn)
    _draw_footer(canvas, chose_label, best_label, loss_delta)

    return canvas


def render_png_bytes(**kwargs) -> bytes:
    img = render_decision(**kwargs)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
