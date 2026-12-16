"""Render a mahjong board snapshot as PNG using Pillow primitives.

No external tile sprites or CJK fonts required: each tile is drawn as a
rounded rectangle with its 2-char label (1m, 5p, E, S, W, N, P, F, C,
or 5mr for aka). This keeps the renderer portable and makes it easy to
run inside the VM where only DejaVu / Liberation fonts are available.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# ---- constants -------------------------------------------------------

HAND_W, HAND_H = 42, 60
RIVER_W, RIVER_H = 28, 40
MELD_W, MELD_H = 28, 40
MARGIN = 6
LINE_GAP = 10

COLOR_BG = (245, 245, 240)
COLOR_TILE_BG = (255, 255, 255)
COLOR_TILE_BORDER = (120, 120, 120)
COLOR_TILE_CALLED = (210, 210, 210)
COLOR_CHOSE = (220, 40, 40)       # red
COLOR_BEST = (40, 160, 40)        # green
COLOR_DORA = (230, 180, 40)       # gold
COLOR_RIICHI = (210, 90, 160)
COLOR_TEXT = (30, 30, 30)
COLOR_MUTED = (110, 110, 110)
SUIT_COLOR = {
    "m": (30, 30, 30),
    "p": (30, 70, 160),
    "s": (40, 120, 40),
}
HONOR_COLOR = {
    "E": (30, 30, 30), "S": (30, 30, 30), "W": (30, 30, 30), "N": (30, 30, 30),
    "P": (150, 150, 150), "F": (40, 120, 40), "C": (200, 40, 40),
}


LATIN_FONT_PATHS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)
CJK_FONT_PATHS = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/fonts-japanese-gothic.ttf",
    "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
    # WSL dev fallback: Windows side Noto JP
    "/mnt/c/Windows/Fonts/NotoSansJP-VF.ttf",
    # In-repo dev fallback if available
    "/home/tatsuya/code/ai_assist/.venv/lib/python3.12/site-packages/japanize_matplotlib/fonts/ipaexg.ttf",
)


def _find_font(paths: tuple[str, ...]) -> str | None:
    for p in paths:
        if Path(p).exists():
            return p
    return None


def _font(size: int, cjk: bool = False) -> ImageFont.ImageFont:
    paths = CJK_FONT_PATHS if cjk else LATIN_FONT_PATHS
    p = _find_font(paths)
    if p:
        return ImageFont.truetype(p, size)
    # fall back the other way (e.g. local dev with only CJK available)
    p = _find_font(LATIN_FONT_PATHS if cjk else CJK_FONT_PATHS)
    if p:
        return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def _tile_colors(label: str):
    if not label:
        return COLOR_TEXT, False
    s = label
    aka = s.endswith("r")
    if aka:
        s = s[:-1]
    if len(s) == 2 and s[1] in "mps":
        c = SUIT_COLOR[s[1]]
        if aka:
            c = (200, 40, 40)
        return c, aka
    if s in HONOR_COLOR:
        return HONOR_COLOR[s], False
    return COLOR_TEXT, False


def _draw_tile(draw: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int,
               label: str, *, called: bool = False,
               border: tuple | None = None, border_width: int = 1,
               face_font: ImageFont.ImageFont | None = None,
               face: str | None = None) -> None:
    bg = COLOR_TILE_CALLED if called else COLOR_TILE_BG
    outline = border if border else COLOR_TILE_BORDER
    bw = border_width if border else 1
    draw.rounded_rectangle([x, y, x + w, y + h],
                           radius=4, fill=bg, outline=outline, width=bw)
    if label and face_font and face is not None:
        color, _ = _tile_colors(label)
        bbox = draw.textbbox((0, 0), face, font=face_font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        tx = x + (w - tw) // 2 - bbox[0]
        ty = y + (h - th) // 2 - bbox[1] - 1
        draw.text((tx, ty), face, font=face_font, fill=color)


def _tile_face(label: str) -> str:
    """How the tile should read inside the box: '1m', '5p', 'E', 'P', '5r'."""
    if not label:
        return ""
    s = label
    if s.endswith("r") and len(s) == 3 and s[1] in "mps":
        return f"5{s[1]}"  # red 5; same reading, caller colors it red
    return s


def _draw_tiles_row(draw, font, x0: int, y0: int, tiles: list[str],
                    tile_w: int, tile_h: int, *,
                    called_flags: list[bool] | None = None,
                    borders: dict[int, tuple] | None = None,
                    gap: int = 2) -> int:
    x = x0
    for i, t in enumerate(tiles):
        called = bool(called_flags and called_flags[i])
        b = borders.get(i) if borders else None
        _draw_tile(draw, x, y0, tile_w, tile_h, t,
                   called=called, border=b,
                   border_width=3 if b else 1,
                   face_font=font, face=_tile_face(t))
        x += tile_w + gap
    return x


def _river_entries(river: list) -> tuple[list[str], list[bool]]:
    tiles, called = [], []
    for r in river:
        tiles.append(r.get("tile", "?"))
        called.append(bool(r.get("called")))
    return tiles, called


ROUND_LABEL_ASCII = ("E", "S", "W", "N")


def _round_ascii(round_index: int, honba: int) -> str:
    g = round_index // 4
    k = (round_index % 4) + 1
    return f"{ROUND_LABEL_ASCII[g]}{k}-{honba}"


def _meld_tiles(meld: dict) -> tuple[list[str], list[bool]]:
    tiles = meld.get("tiles") or meld.get("hand") or []
    tiles = [str(t) for t in tiles]
    # mark the called tile if encoded (some melds have a "called" flag per
    # tile; here we leave them all un-called for display simplicity)
    return tiles, [False] * len(tiles)


def _player_header(seat: int, name: str, score: int, dealer_seat: int,
                   my_seat: int, riichi: bool) -> str:
    tag = " (dealer)" if seat == dealer_seat else ""
    you = "  <- you" if seat == my_seat else ""
    riichi_tag = "  [RIICHI]" if riichi else ""
    return f"{name}{tag}  {score:,}{riichi_tag}{you}"


def render_decision(*, state, my_seat: int, names: list[str],
                    chose_label: str, best_label: str, loss_delta: float,
                    chose_tile: str | None, best_tile: str | None,
                    turn: int) -> Image.Image:
    W, H = 1280, 900
    img = Image.new("RGB", (W, H), COLOR_BG)
    draw = ImageDraw.Draw(img)
    f_head = _font(22, cjk=True)
    f_sub = _font(16, cjk=True)
    f_tile_hand = _font(22)
    f_tile_small = _font(14)
    f_text = _font(16, cjk=True)

    # --- header ----------------------------------------------------------
    y = MARGIN
    rl = _round_ascii(state.round_index, state.honba)
    header = (f"Round {rl}   Turn {turn}   Wall {state.remaining}   "
              f"Honba {state.honba}   Kyotaku {state.kyotaku}")
    draw.text((MARGIN, y), header, font=f_head, fill=COLOR_TEXT)
    # dora shown as mini tiles on the right
    dora_x = W - MARGIN - len(state.dora) * (RIVER_W + 2) - 70
    draw.text((dora_x - 50, y + 2), "Dora:", font=f_text, fill=COLOR_TEXT)
    for i, dt in enumerate(state.dora):
        _draw_tile(draw, dora_x + i * (RIVER_W + 2), y - 2,
                   RIVER_W, RIVER_H, dt,
                   border=COLOR_DORA, border_width=2,
                   face_font=f_tile_small, face=_tile_face(dt))
    y += 32

    # --- player order: self first then shimocha/toimen/kamicha ---------
    # display order = [0, 1, 2, 3] by seat for readability (seat index labeled)
    y += 6
    for seat in range(4):
        p = state.players[seat]
        hd = _player_header(seat, names[seat], p.score,
                            state.dealer, my_seat, p.riichi)
        draw.text((MARGIN, y), f"[{seat}] {hd}", font=f_sub, fill=COLOR_TEXT)
        y += 22

        # melds
        meld_x = MARGIN + 30
        if p.melds:
            draw.text((MARGIN, y + 8), "melds:", font=f_text, fill=COLOR_MUTED)
            cx = meld_x + 50
            for meld in p.melds:
                tiles, _ = _meld_tiles(meld)
                mtype = meld.get("type", "")
                draw.text((cx, y + 6), mtype, font=f_text, fill=COLOR_MUTED)
                cx += 44
                cx = _draw_tiles_row(draw, f_tile_small, cx, y + 2,
                                     tiles, MELD_W, MELD_H)
                cx += 10
        # rivers
        tiles, called = _river_entries(p.river)
        draw.text((MARGIN, y + 48), "river:", font=f_text, fill=COLOR_MUTED)
        _draw_tiles_row(draw, f_tile_small, MARGIN + 50, y + 42,
                        tiles, RIVER_W, RIVER_H, called_flags=called)
        y += 96

    # --- my hand ---------------------------------------------------------
    y += 10
    draw.text((MARGIN, y), f"YOUR HAND  (seat {my_seat}):",
              font=f_head, fill=COLOR_TEXT)
    y += 30
    me = state.players[my_seat]
    hand_tiles = list(me.hand)
    borders: dict[int, tuple] = {}
    # highlight chose / best among hand tiles (first matching position)
    def _first_match(tile_list: list[str], face: str) -> int | None:
        for i, t in enumerate(tile_list):
            if _tile_face(t) == face:
                return i
        return None
    if chose_tile:
        i = _first_match(hand_tiles, chose_tile)
        if i is not None:
            borders[i] = COLOR_CHOSE
    if best_tile and best_tile != chose_tile:
        i = _first_match(hand_tiles, best_tile)
        if i is not None:
            borders[i] = COLOR_BEST
    cursor = _draw_tiles_row(draw, f_tile_hand, MARGIN, y, hand_tiles,
                             HAND_W, HAND_H, borders=borders, gap=3)

    # draw tile (pending), separated from the sorted hand
    if me.draw:
        cursor += 24
        draw.line([cursor - 12, y + 10, cursor - 12, y + HAND_H - 10],
                  fill=COLOR_MUTED, width=1)
        draw_border = None
        if chose_tile and _tile_face(me.draw) == chose_tile:
            draw_border = COLOR_CHOSE
        elif best_tile and _tile_face(me.draw) == best_tile:
            draw_border = COLOR_BEST
        _draw_tile(draw, cursor, y, HAND_W, HAND_H, me.draw,
                   border=draw_border, border_width=3 if draw_border else 1,
                   face_font=f_tile_hand, face=_tile_face(me.draw))
        draw.text((cursor, y + HAND_H + 4), "drew",
                  font=f_sub, fill=COLOR_MUTED)

    # --- decision summary ------------------------------------------------
    y += HAND_H + 36
    draw.text((MARGIN, y),
              f"Chose:  {chose_label}", font=f_head, fill=COLOR_CHOSE)
    y += 28
    draw.text((MARGIN, y),
              f"Best:   {best_label}", font=f_head, fill=COLOR_BEST)
    y += 28
    draw.text((MARGIN, y),
              f"Loss:   {loss_delta:.4f}", font=f_head, fill=COLOR_TEXT)
    return img


def render_png_bytes(**kwargs) -> bytes:
    import io
    img = render_decision(**kwargs)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
