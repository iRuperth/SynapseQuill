"""
match_scenes.py — draw a match reel as a run of broadcast scenes instead of one
static screen: the result as a hook, both starting elevens on a pitch, a scene
per goal (with a diagram of the shot drawn from ESPN's own description of it),
per card, per missed penalty and per minute with changes, the final whistle with
the stats, and the league table with the call to action.

When each scene is on screen is scene_timeline's job (the scenes follow the
voice); this module only draws. Every frame is Pillow over the crowd backdrop,
as before, so nothing new has to be downloaded beyond the crests already used.

Nothing drawn here goes beyond the data. The shot diagram shows the zone ESPN
names and the corner it names, and is left out when the description is
missing; card counts appear only when cards are on record, since a feed that
carries no cards has not reported zero of them; the table appears only when
its source's table_after has shown it to be the table right after this match; an
eleven whose formation nobody reported is laid out for reading and labelled so.
The shirts are drawn, in each side's colour: there are no photographs of players
here, because the channel has no right to any.

Vertical (9:16) only: the 16:9 render keeps animated_graphics' single screen,
whose proportions were tuned for that frame.
"""

import io
import math
import random
import re
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import zip_longest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from core import competitions

from . import goal_play
from .animated_graphics import _team_abbr
from .formations import shapes_of, spots
from .lineups import Change, formation_label, keeper_of, sides_known
from .match_monitor import Card, Goal, Lineup, Match, MissedPenalty
from .mvp import mvp_of, why_shown
from .scene_timeline import Scene, events_in_order, minute_num, soft_cut
from .scoreline import credited_side, running_scores, side_of

_LOGO_PATH = Path(__file__).resolve().parent.parent / "assets" / "logos" / "f88tball-tight.png"

BG = (11, 16, 32)
WHITE = (255, 255, 255)
MUTED = (170, 180, 206)
GOLD = (212, 175, 80)
TEAL = (45, 212, 191)
YELLOW = (250, 204, 21)
RED = (232, 52, 52)
INK = (8, 12, 24)
PANEL = (9, 13, 26, 190)
EDGE = (255, 255, 255, 40)
GRASS = ((20, 72, 44, 255), (25, 82, 51, 255))
LINE = (236, 246, 240, 220)
FOLLOW_RED = (214, 34, 34)
ON_GREEN = (46, 204, 113)
KEEPER = (58, 68, 96)               # a keeper's shirt: never the side's own colour

# Vertical layout as fractions of the frame height. Everything sits below the
# phone's status bar and above the captions (0.62), clear of the Shorts UI that
# covers the bottom ~27% of the screen.
_LOGO_TOP, _LOGO_W = 0.050, 0.28
_BUG_TOP, _BUG_H = 0.110, 0.044
_HEAD_Y, _NAME_Y, _TEAM_Y = 0.205, 0.262, 0.296
_PANEL_TOP, _PANEL_BOTTOM = 0.318, 0.603
# The MVP's band at the foot of the final card, under the statistics.
# How long a scene takes to leave, in seconds; and the scenes that carry the
# running score.
_EXIT = 0.18
_SCORED = ("goal", "card", "sub", "miss", "woodwork")
_MVP_H = 0.071
# A goal's panel runs closer to the captions (their glyphs start near 0.645):
# every pixel of it goes to the pitch, the part people look at.
_GOAL_PANEL_BOTTOM = 0.628
# An eleven has no running score above it, so its pitch starts higher up.
_XI_NAME_Y, _XI_TAG_Y, _XI_PANEL_TOP = 0.130, 0.170, 0.196
# An eleven being read out: how faint a shirt is until its player is named, and
# how long it takes to light up.
_XI_WAITING, _XI_LIGHT = 0.36, 0.28

_STAGE_ES = {
    "final": "FINAL", "semifinals": "SEMIFINALES",
    "quarterfinals": "CUARTOS DE FINAL", "round-of-16": "OCTAVOS DE FINAL",
    "round-of-32": "DIECISEISAVOS", "knockout-round-playoffs": "PLAY-OFF",
    "league-phase": "FASE LIGA", "group-stage": "FASE DE GRUPOS",
}

# ESPN card reasons -> on-screen Spanish. Unknown reasons are not shown.
_REASON_ES = {
    "a bad foul": "Falta dura", "a foul": "Falta", "foul": "Falta",
    "hand ball": "Mano", "handball": "Mano", "dissent": "Protestar",
    "argument": "Protestar", "unsporting behaviour": "Conducta antideportiva",
    "time wasting": "Perder tiempo", "excessive celebration": "Celebración",
    "simulation": "Simulación", "professional foul": "Falta táctica",
    "serious foul play": "Juego brusco grave", "violent conduct": "Conducta violenta",
}

_FONT_FILES = {
    "head": ["/System/Library/Fonts/Supplemental/Impact.ttf",
             "/System/Library/Fonts/Supplemental/Arial Black.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "cond": ["/System/Library/Fonts/Supplemental/DIN Condensed Bold.ttf",
             "/System/Library/Fonts/Supplemental/Arial Narrow Bold.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
}


@lru_cache(maxsize=512)
def _font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    for path in _FONT_FILES[kind]:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


# ── Small maths ──────────────────────────────────────────────────────────
def _clamp(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def _p(t: float, start: float, dur: float) -> float:
    """Progress 0..1 of an animation that starts at `start` and lasts `dur`."""
    return _clamp((t - start) / dur) if dur > 0 else float(t >= start)


def _out(x: float) -> float:
    return 1 - (1 - _clamp(x)) ** 3


def _back(x: float) -> float:
    """Ease-out with a small overshoot, for things that pop."""
    x = _clamp(x)
    return 1 + 2.70158 * (x - 1) ** 3 + 1.70158 * (x - 1) ** 2


# ── Colour ───────────────────────────────────────────────────────────────
def _hex(code: str) -> tuple[int, int, int] | None:
    code = (code or "").strip().lstrip("#")
    if len(code) != 6:
        return None
    try:
        return tuple(int(code[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None


def _lum(c) -> float:
    return (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255


def _sat(c) -> float:
    hi, lo = max(c), min(c)
    return 0.0 if hi == 0 else (hi - lo) / hi


def _mix(a, b, f: float):
    return tuple(int(a[i] + (b[i] - a[i]) * f) for i in range(3))


def _accent(codes, fallback):
    """A team's colour made to read on the dark backdrop: its first vivid colour
    lifted toward white until bright enough, white for a white club, else the
    brand fallback."""
    cols = [c for c in (_hex(h) for h in codes or ()) if c]
    if cols and _lum(cols[0]) > 0.85 and _sat(cols[0]) < 0.15:
        return (238, 238, 238)          # a white club stays white (Real Madrid)
    vivid = [c for c in cols if _sat(c) > 0.3 and _lum(c) > 0.06]
    if vivid:
        c = vivid[0]
        while _lum(c) < 0.33:
            c = _mix(c, WHITE, 0.16)
        return c
    if any(_lum(c) > 0.85 for c in cols):
        return (238, 238, 238)
    return fallback


def side_accents(match: Match):
    home = _accent(match.home_colors, GOLD)
    away = _accent(match.away_colors, TEAL)
    if sum(abs(home[i] - away[i]) for i in range(3)) < 90:
        # Two reds (or two whites) would read as one team: move the away side
        # to its other colour, or to the brand teal.
        others = [c for c in (_hex(h) for h in match.away_colors[1:]) if c]
        alt = _accent(tuple(f"{c[0]:02x}{c[1]:02x}{c[2]:02x}" for c in others), TEAL)
        away = alt if sum(abs(home[i] - alt[i]) for i in range(3)) >= 90 else TEAL
    return home, away


# ── Sprites (small RGBA images, cached) ─────────────────────────────────
def _sprite_pad(stroke: int = 0, shadow: bool = False) -> int:
    """Transparent margin round a text sprite's glyphs (room for the shadow)."""
    return stroke + (10 if shadow else 4)


@lru_cache(maxsize=1024)
def _text_sprite(text: str, kind: str, size: int, fill=WHITE, stroke: int = 0,
                 stroke_fill=INK, shadow: bool = False) -> Image.Image:
    f = _font(kind, size)
    left, top, right, bottom = f.getbbox(text, stroke_width=stroke)
    pad = _sprite_pad(stroke, shadow)
    img = Image.new("RGBA", (right - left + 2 * pad, bottom - top + 2 * pad), (0, 0, 0, 0))
    if shadow:
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).text((pad - left + 4, pad - top + 6), text, font=f,
                                fill=(0, 0, 0, 170), stroke_width=stroke,
                                stroke_fill=(0, 0, 0, 170))
        img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(5)))
    ImageDraw.Draw(img).text((pad - left, pad - top), text, font=f, fill=fill,
                             stroke_width=stroke, stroke_fill=stroke_fill)
    return img


@lru_cache(maxsize=256)
def _pill_sprite(text: str, kind: str, size: int, fg, bg, outline=None,
                 pad_x: int = 22, pad_y: int = 10, icon: str = "") -> Image.Image:
    label = _text_sprite(text, kind, size, fg)
    icon_w = int(size * 0.9) + 10 if icon else 0
    w, h = label.width + 2 * pad_x + icon_w, label.height + 2 * pad_y
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=h // 2, fill=bg,
                        outline=outline, width=3 if outline else 0)
    if icon:
        _draw_icon(d, icon, pad_x, (h - size * 0.9) / 2, size * 0.9)
    img.alpha_composite(label, (pad_x + icon_w, pad_y))
    return img


def _draw_icon(d: ImageDraw.ImageDraw, icon: str, x: float, y: float, s: float) -> None:
    """Drawn icons (no emoji font needed): ball, yellow/red card, bell, star."""
    if icon == "ball":
        r = s / 2
        cx, cy = x + r, y + r
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(246, 246, 246),
                  outline=INK, width=max(1, int(r * 0.12)))
        k = r * 0.42
        d.polygon([(cx, cy - k), (cx + k * .95, cy - k * .3), (cx + k * .58, cy + k * .8),
                   (cx - k * .58, cy + k * .8), (cx - k * .95, cy - k * .3)], fill=INK)
    elif icon in ("yellow", "red"):
        w = s * 0.7
        d.rounded_rectangle([x + (s - w) / 2, y, x + (s + w) / 2, y + s], radius=s * 0.12,
                            fill=YELLOW if icon == "yellow" else RED)
    elif icon == "bell":
        cx = x + s / 2
        d.pieslice([x + s * .12, y + s * .08, x + s * .88, y + s * .95], 180, 360, fill=WHITE)
        d.rectangle([x + s * .12, y + s * .5, x + s * .88, y + s * .78], fill=WHITE)
        d.polygon([(x + s * .02, y + s * .82), (x + s * .98, y + s * .82),
                   (x + s * .88, y + s * .66), (x + s * .12, y + s * .66)], fill=WHITE)
        d.ellipse([cx - s * .11, y + s * .84, cx + s * .11, y + s * 1.04], fill=WHITE)
    elif icon == "star":
        cx, cy, r = x + s / 2, y + s * 0.53, s / 2
        d.polygon([(cx + (r if k % 2 == 0 else r * 0.42) * math.sin(math.pi * k / 5),
                    cy - (r if k % 2 == 0 else r * 0.42) * math.cos(math.pi * k / 5))
                   for k in range(10)], fill=INK)


@lru_cache(maxsize=64)
def _panel_sprite(w: int, h: int, radius: int = 28, fill=PANEL, outline=EDGE) -> Image.Image:
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius,
                                          fill=fill, outline=outline, width=2)
    return img


@lru_cache(maxsize=128)
def _shirt_sprite(number: str, color, size: int) -> Image.Image:
    """A football shirt `size` px wide in the side's colour, with its number.
    Drawn three times over and shrunk, so the slanted sleeves come out clean."""
    k = 3
    w, h = size * k, int(size * 0.94) * k
    img = Image.new("RGBA", (w + 8 * k, h + 12 * k), (0, 0, 0, 0))
    ox, oy = 4 * k, 3 * k

    def pts(*points):
        return [(ox + x * w, oy + y * h) for x, y in points]

    body = pts((.30, .02), (.40, .09), (.60, .09), (.70, .02), (.99, .22), (.87, .46),
               (.76, .39), (.76, .98), (.24, .98), (.24, .39), (.13, .46), (.01, .22))
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).polygon([(x, y + 5 * k) for x, y in body], fill=(0, 0, 0, 120))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(3 * k)))
    d = ImageDraw.Draw(img)
    dark = _lum(color) < 0.55
    edge = WHITE if dark else INK
    d.polygon(body, fill=(*color, 255))
    trim = _mix(color, WHITE if dark else INK, 0.35)
    d.polygon(pts((.91, .36), (.87, .46), (.76, .39), (.76, .28)), fill=(*trim, 255))
    d.polygon(pts((.09, .36), (.13, .46), (.24, .39), (.24, .28)), fill=(*trim, 255))
    d.line([*body, body[0]], fill=(*edge, 255), width=max(2, int(size * 0.028)) * k,
           joint="curve")
    img = img.resize((img.width // k, img.height // k), Image.LANCZOS)
    if number:
        label = _text_sprite(number, "head", int(size * 0.44), edge)
        img.alpha_composite(label, ((img.width - label.width) // 2,
                                    int(3 + size * 0.94 * 0.53 - label.height / 2)))
    return img


@lru_cache(maxsize=16)
def _arrow_sprite(up: bool, size: int) -> Image.Image:
    """The substitution board's arrow in a disc: green up for who comes on, red
    down for who goes off."""
    k = 3
    s = size * k
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([0, 0, s - 1, s - 1], fill=(*(ON_GREEN if up else RED), 255))
    pts = [(.5, .2), (.78, .5), (.6, .5), (.6, .8), (.4, .8), (.4, .5), (.22, .5)]
    d.polygon([(x * s, (y if up else 1 - y) * s) for x, y in pts], fill=WHITE)
    return img.resize((size, size), Image.LANCZOS)


_CREST_RAW: dict[str, Image.Image | None] = {}


def _crest_raw(url: str) -> Image.Image | None:
    if not url:
        return None
    if url not in _CREST_RAW:
        try:
            import requests
            r = requests.get(url, timeout=20)
            r.raise_for_status()
            _CREST_RAW[url] = Image.open(io.BytesIO(r.content)).convert("RGBA")
        except Exception:  # noqa: BLE001
            _CREST_RAW[url] = None
    return _CREST_RAW[url]


@lru_cache(maxsize=64)
def _crest_sprite(url: str, size: int, name: str, accent) -> Image.Image:
    """The club's crest fitted into size×size, or a round badge with its
    initials when the feed has no crest (the lower Catalan tiers).

    Fitted both ways: trimmed to what is actually drawn, then scaled up or
    down until it fills the box. Shrinking only, a 60-pixel thumbnail stayed
    60 pixels — San Lorenzo's crest on the 10-0 reel, at a fraction of
    Rōnin's — and a crest with wide transparent margins looked smaller than
    its rival's in a box of the same size."""
    raw = _crest_raw(url)
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    if raw is not None:
        c = raw.crop(raw.getchannel("A").getbbox() or (0, 0, raw.width, raw.height))
        k = size / max(c.width, c.height)
        c = c.resize((max(1, round(c.width * k)), max(1, round(c.height * k))), Image.LANCZOS)
        img.alpha_composite(c, ((size - c.width) // 2, (size - c.height) // 2))
        return img
    d = ImageDraw.Draw(img)
    d.ellipse([2, 2, size - 3, size - 3], fill=(*_mix(accent, INK, 0.55), 255),
              outline=accent, width=max(2, size // 28))
    label = _text_sprite(_team_abbr(name), "cond", int(size * 0.36), WHITE)
    img.alpha_composite(label, ((size - label.width) // 2, (size - label.height) // 2))
    return img


@lru_cache(maxsize=16)
def _card_sprite(color, w: int, h: int) -> Image.Image:
    img = Image.new("RGBA", (w + 24, h + 24), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([14, 16, w + 14, h + 16], radius=w // 9,
                                         fill=(0, 0, 0, 150))
    img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(6)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([8, 8, w + 8, h + 8], radius=w // 9, fill=(*color, 255))
    shine = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shine).polygon([(8, 8), (8 + w * .55, 8), (8, 8 + h * .5)],
                                  fill=(255, 255, 255, 60))
    return Image.alpha_composite(img, shine)


def _blit(base: Image.Image, sprite: Image.Image, cx: float, cy: float, *,
          alpha: float = 1.0, scale: float = 1.0, anchor: str = "c") -> None:
    """Composite `sprite` onto `base` centred (anchor 'c'), left-aligned ('l')
    or right-aligned ('r') at (cx, cy), faded and scaled, clipped to the frame."""
    if alpha <= 0.01 or scale <= 0.01:
        return
    s = sprite
    if abs(scale - 1.0) > 0.005:
        s = s.resize((max(1, int(s.width * scale)), max(1, int(s.height * scale))),
                     Image.BILINEAR)
    if alpha < 0.995:
        s = s.copy()
        s.putalpha(s.getchannel("A").point(lambda v, a=alpha: int(v * a)))
    x = cx - s.width / 2 if anchor == "c" else cx if anchor == "l" else cx - s.width
    x, y = int(round(x)), int(round(cy - s.height / 2))
    sx, sy = max(0, -x), max(0, -y)
    ex, ey = min(s.width, base.width - x), min(s.height, base.height - y)
    if ex <= sx or ey <= sy:
        return
    base.alpha_composite(s, (x + sx, y + sy), (sx, sy, ex, ey))


def _scoreline(img: Image.Image, home: int, away: int, cx: float, cy: float, *,
               size: int, offset: float, room: float, dash: Image.Image,
               fills=(WHITE, WHITE), alpha: float = 1.0, scale: float = 1.0,
               **style) -> None:
    """A score drawn as one group — home number, dash, away number — centred on
    `cx`. Each number keeps the distance from the dash that a single digit has
    when centred `offset` px from `cx`, and grows AWAY from it. A two-digit
    score wider than `room` (the space it may take between the crests) is drawn
    smaller as a whole; one digit a side keeps its size and its dash on `cx`.

    Every scoreline used to be two numbers centred at fixed points either side
    of the dash: right for one digit each, and wrong for ten — Rōnin FC 10-0 San
    Lorenzo put its "10" on top of the dash."""
    zero = _text_sprite("0", "head", size, fills[0], **style).width
    # A number's inner (sprite) edge to the dash centre — never so close that
    # the glyph touches the dash: the cover's layout left 0.7 px between them.
    pad = _sprite_pad(style.get("stroke", 0), style.get("shadow", False))
    inner = max(offset - zero / 2, dash.width / 2 - pad + dash.height * 0.65)
    hs = _text_sprite(str(home), "head", size, fills[0], **style)
    as_ = _text_sprite(str(away), "head", size, fills[1], **style)
    for _ in range(4):
        wide = hs.width + as_.width + 2 * inner
        if max(home, away) < 10 or wide <= room or size <= 24:
            break
        size = max(24, int(size * (room - 2 * inner) / (hs.width + as_.width)))
        hs = _text_sprite(str(home), "head", size, fills[0], **style)
        as_ = _text_sprite(str(away), "head", size, fills[1], **style)
    # One digit a side keeps the dash on cx, as it always was; a longer score is
    # centred as a group, so the "10" does not crowd its crest.
    x = cx if max(home, away) < 10 else cx + (hs.width - as_.width) / 2
    _blit(img, hs, x - inner, cy, alpha=alpha, scale=scale, anchor="r")
    _blit(img, as_, x + inner, cy, alpha=alpha, scale=scale, anchor="l")
    _blit(img, dash, x, cy, alpha=alpha)


def _wrap(text: str, f: ImageFont.FreeTypeFont, max_w: float, max_lines: int = 2) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if not cur or f.getlength(trial) <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def _fit(text: str, kind: str, size: int, max_w: float, floor: int = 22) -> int:
    while size > floor and _font(kind, size).getlength(text) > max_w:
        size -= 2
    return size


def _fit_name(name: str, kind: str, size: int, max_w: float, floor: int = 20) -> tuple[str, int]:
    """A player's name and the size it fits at. One too long for its place even
    at the smallest size goes by its last part ("Alexander-Arnold" -> "Arnold"),
    and a single long word is cut: in a line of five or six there is no room."""
    parts = re.split(r"(?<=[\s-])", name)
    for i in range(len(parts)):
        text = "".join(parts[i:])
        size_at = _fit(text, kind, size, max_w, floor)
        if (i == 0 or len(text) > 3) and _font(kind, size_at).getlength(text) <= max_w:
            return text, size_at
    text = max(parts, key=len).strip(" -")
    while len(text) > 4 and _font(kind, floor).getlength(text + ".") > max_w:
        text = text[:-1]
    return text + ".", floor


def _short_name(name: str, limit: int = 16) -> str:
    """'Aurélien Tchouaméni' -> 'Tchouaméni'; short names stay whole."""
    parts = (name or "").split()
    while len(" ".join(parts)) > limit and len(parts) > 1:
        parts = parts[1:]
    return " ".join(parts) or name


def _minute_label(minute: str) -> str:
    return f"{str(minute).replace(chr(39), '')}'"


# ── The shot diagram ─────────────────────────────────────────────────────
# Zones on the ground, in metres: x across the pitch (shooter's right positive),
# y out from the goal line. (x0, x1, y0, y1) and the point the shot starts from.
_ZONES = {
    "box_centre": ((-9.16, 9.16, 5.5, 16.5), (0.0, 12.0)),
    "close_range": ((-5.5, 5.5, 0.6, 5.5), (0.0, 3.4)),
    "outside_box": ((-20.16, 20.16, 16.5, 27.0), (0.0, 21.5)),
    "free_kick": ((-20.16, 20.16, 16.5, 27.0), (0.0, 22.0)),
    "box_left": ((-20.16, -9.16, 0.0, 16.5), (-14.0, 10.0)),
    "box_right": ((9.16, 20.16, 0.0, 16.5), (14.0, 10.0)),
    "six_left": ((-9.16, -3.66, 0.0, 5.5), (-6.4, 3.0)),
    "six_right": ((3.66, 9.16, 0.0, 5.5), (6.4, 3.0)),
    "angle_left": ((-20.16, -9.16, 0.0, 5.5), (-14.0, 3.0)),
    "angle_right": ((9.16, 20.16, 0.0, 5.5), (14.0, 3.0)),
    "long_range": ((-14.0, 14.0, 32.0, 36.0), (0.0, 33.5)),
    "long_left": ((-34.0, -20.16, 16.5, 30.0), (-25.0, 22.0)),
    "long_right": ((20.16, 34.0, 16.5, 30.0), (25.0, 22.0)),
}
# Where in the goal mouth: (u across, -1 left post .. 1 right post; v up, 0..1).
_TARGETS = {
    "bottom_left": (-0.78, 0.17), "bottom_right": (0.78, 0.17),
    "top_left": (-0.8, 0.8), "top_right": (0.8, 0.8),
    "centre": (0.0, 0.33), "high_centre": (0.0, 0.82),
}


class _Pitch:
    """A pitch in perspective from behind the shooter, fitted into a box.

    Normally the attacking third; deeper when the move came from further out,
    and the whole pitch for a goal from the halfway line or from one box to the
    other, the perspective flattening as it deepens so the far end still fits.
    The goal is drawn larger than to scale (GOAL_X wider, GOAL_Z taller) so the
    corner it went in reads at phone size; the pitch itself is to scale
    (105 x 68 m).
    """

    GOAL_X, GOAL_Z = 2.2, 2.7

    def __init__(self, box, ymax: float = 30.0, fit=()):
        self.x0, self.y0, self.x1, self.y1 = box
        self.ymax = ymax
        self.cx = (self.x0 + self.x1) / 2
        # How much larger the near edge is drawn than the goal line: 2 for the
        # attacking third, flattening toward 1.35 for the whole pitch.
        self.ratio = 2.0 if ymax <= 42 else max(1.35, 2.0 - 0.65 * (ymax - 42) / 63)
        # As close as the penalty box allows, pulled back only as far as the
        # points in `fit` (the strike, the move) need: a corner kick widens the
        # view to its flag, a shot from the spot does not. A deep view always
        # shows the pitch's full width at its near edge.
        half = (self.x1 - self.x0) / 2 - 14
        self.f = half * self._d(16.5) / 20.16
        if ymax > 42:
            near = min(ymax, 105.0)
            fit = [*fit, (-34.0, near), (34.0, near)]
        for x, y in fit:
            if abs(x) > 1 and -1 <= y <= ymax:
                self.f = min(self.f, half * self._d(y) / (abs(x) + 3))
        self.goal_w = 3.66 * self.GOAL_X
        self.goal_h = 2.44 * self.GOAL_Z
        self.gy0 = self.y0 + 10 + self.goal_h * self.f / self.ratio
        self.gy1 = self.y1

    def _d(self, y: float) -> float:
        return 1 + (self.ratio - 1) * (self.ymax - y) / self.ymax

    def __call__(self, x: float, y: float, z: float = 0.0) -> tuple[float, float]:
        d = self._d(y)
        span = 1 - 1 / self.ratio
        sy = self.gy1 - (self.gy1 - self.gy0) * (1 - 1 / d) / span
        return self.cx + x * self.f / d, sy - z * self.f / d

    def scale(self, y: float) -> float:
        return self.f / self._d(y)


_SURROUND = (14, 46, 31, 255)       # the grass beyond the lines, darker


def _pitch_base(box, ymax: float, fit=(), flag: float | None = None
                ) -> tuple[Image.Image, _Pitch]:
    """Grass, lines, goal and net — the part of the diagram that never moves.
    `flag` puts a corner flag at that end of the goal line (x = -34 or 34)."""
    pitch = _Pitch(box, ymax, fit)
    img = Image.new("RGBA", (int(box[2]) + 2, int(box[3]) + 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # The surround first, then the pitch's own striped grass inside the lines,
    # so the touchline and the corner read as edges.
    d.polygon([pitch(-80, -3), pitch(80, -3), pitch(80, ymax), pitch(-80, ymax)],
              fill=_SURROUND)
    end = min(ymax, 105.0)
    stripe = 4.0 if ymax <= 42 else 7.5
    y, k = 0.0, 0
    while y < end:
        y2 = min(y + stripe, end)
        d.polygon([pitch(-34, y), pitch(34, y), pitch(34, y2), pitch(-34, y2)],
                  fill=GRASS[k % 2])
        y, k = y2, k + 1
    w = 3

    def line(*pts):
        d.line([pitch(*p) for p in pts], fill=LINE, width=w, joint="curve")

    def curve(points):
        d.line([pitch(x, y) for x, y in points], fill=LINE, width=w)

    def spot(x, y):
        sx, sy = pitch(x, y)
        r = max(3, pitch.scale(y) * 0.25)
        d.ellipse([sx - r, sy - r * 0.6, sx + r, sy + r * 0.6], fill=LINE)

    line((-34, 0), (34, 0))
    line((-34, 0), (-34, end))
    line((34, 0), (34, end))
    quarter = np.linspace(0, math.pi / 2, 10)
    for cx in (-34, 34):                         # corner arcs, 1 m
        curve([(cx - math.copysign(1, cx) * math.cos(a), math.sin(a)) for a in quarter])
    line((-20.16, 0), (-20.16, 16.5), (20.16, 16.5), (20.16, 0))
    line((-9.16, 0), (-9.16, 5.5), (9.16, 5.5), (9.16, 0))
    curve([(9.15 * math.sin(a), 11 + 9.15 * math.cos(a)) for a in np.linspace(-0.93, 0.93, 24)])
    spot(0, 11)
    if ymax >= 52.5:                             # halfway line and centre circle
        line((-34, 52.5), (34, 52.5))
        curve([(9.15 * math.sin(a), 52.5 + 9.15 * math.cos(a))
               for a in np.linspace(0, 2 * math.pi, 48)])
        spot(0, 52.5)
    if ymax >= 88.5:                             # the other box
        line((-20.16, 105), (-20.16, 88.5), (20.16, 88.5), (20.16, 105))
        line((-9.16, 105), (-9.16, 99.5), (9.16, 99.5), (9.16, 105))
        curve([(9.15 * math.sin(a), 94 - 9.15 * math.cos(a))
               for a in np.linspace(-0.93, 0.93, 24)])
        spot(0, 94)
    if ymax >= 105:
        line((-34, 105), (34, 105))
        for cx in (-34, 34):
            curve([(cx - math.copysign(1, cx) * math.cos(a), 105 - math.sin(a))
                   for a in quarter])

    if flag is not None:                         # the corner flag the kick came from
        bx, by = pitch(flag, 0)
        top = pitch(flag, 0, 1.6 * pitch.GOAL_Z)
        d.line([(bx, by), top], fill=WHITE, width=max(3, int(pitch.scale(0) * 0.12)))
        fh = max(14.0, (by - top[1]) * 0.42)
        inward = -math.copysign(1, flag)
        d.polygon([top, (top[0] + inward * fh * 1.25, top[1] + fh / 2), (top[0], top[1] + fh)],
                  fill=GOLD)

    # Net: a mesh between the frame and a back bar 2 m behind the line.
    gw, gh = pitch.goal_w, pitch.goal_h
    net = (255, 255, 255, 70)
    for i in range(13):
        x = -gw + 2 * gw * i / 12
        d.line([pitch(x, 0, gh), pitch(x, -2.0, gh * 0.85), pitch(x, -2.0, 0)], fill=net, width=1)
    for j in range(7):
        z = gh * j / 6
        d.line([pitch(-gw, -2.0, z * 0.85), pitch(gw, -2.0, z * 0.85)], fill=net, width=1)
    for side in (-1, 1):
        d.line([pitch(side * gw, 0, gh), pitch(side * gw, -2.0, gh * 0.85),
                pitch(side * gw, -2.0, 0)], fill=net, width=1)
    post = max(5, int(pitch.scale(0) * 0.25))
    d.line([pitch(-gw, 0, 0), pitch(-gw, 0, gh), pitch(gw, 0, gh), pitch(gw, 0, 0)],
           fill=WHITE, width=post, joint="curve")
    return img, pitch


@dataclass
class _Pass:
    """One ball of the move, in pitch metres."""
    a: tuple[float, float]                      # where it was played from
    b: tuple[float, float]                      # where it was received
    cross: bool = False
    by: str = ""                                # who played it
    shot: bool = False                          # an attempt the goal came back off


@dataclass
class _Shot:
    """One goal as the diagram draws it, in pitch metres (x across, shooter's
    right positive; y out from the goal line) and goal-mouth fractions."""
    start: tuple[float, float]                  # where it was struck
    target: tuple[float, float]                 # (u, v): -1..1 post to post, 0..1 up
    zone: str | None                            # the description's zone, lit up
    head: bool = False
    volley: bool = False
    passes: list[_Pass] = field(default_factory=list)   # the move; the last is the assist


# How far out the drawn pitch reaches. The attacking half is the widest
# single view; a move that started in the scorer's own half is shown on the
# whole pitch first, and a strike from beyond _DEEP is drawn on the whole pitch
# throughout (_FULL: the far goal line plus a little behind it).
_HALF, _DEEP, _FULL = 52.5, 38.0, 107.0


def _world(X: float, Y: float) -> tuple[float, float]:
    """Opta coordinates (attacking toward X=100, Y=0 its right touchline) ->
    diagram metres on a 105 x 68 pitch."""
    return (50.0 - Y) * 0.68, (100.0 - X) * 1.05


def _shot_spec(play: goal_play.GoalPlay, geo: dict | None) -> _Shot | None:
    """The shot to draw: from the play-by-play's coordinates when there are
    some, else from the zone and corner the description names, else None."""
    head = play.body == "head"
    if geo:
        mouth = geo.get("mouth")
        if mouth and mouth[0]:
            u = max(-0.95, min(0.95, (50.0 - mouth[0]) / 4.8))
            # Opta's goal mouth puts the crossbar at Z 38.
            v = (max(0.06, min(0.94, mouth[1] / 38.0)) if mouth[1]
                 else _TARGETS.get(play.placement, (0.0, 0.33))[1])
        elif play.placement:
            u, v = _TARGETS[play.placement]
        else:
            return None
        passes = [_Pass(_world(*b["from"]), _world(*b["to"]), b.get("cross", False),
                        b.get("by", ""), b.get("shot", False)) for b in geo.get("build") or []]
        return _Shot(start=_world(*geo["shot"]), target=(u, v), zone=play.origin,
                     head=head, volley=bool(geo.get("volley")), passes=passes)
    if play.drawable:
        start = (0.0, 11.0) if play.origin == "penalty" else _ZONES[play.origin][1]
        return _Shot(start=start, target=_TARGETS[play.placement], zone=play.origin,
                     head=head)
    return None


def _span(points, zone: str | None, cap: float) -> float:
    """How deep a view must reach for these points (and the description's
    zone), between 24 m and `cap`."""
    far = max(y for _, y in points) + 4.0
    if zone in _ZONES:
        far = max(far, _ZONES[zone][0][3] + 1.0)
    return max(24.0, min(cap, far))


def _corner_flag(shot: _Shot) -> float | None:
    """-34 or 34 when the move began with a kick from that corner, else None."""
    if shot.passes and abs(shot.passes[0].a[0]) >= 32.5 and shot.passes[0].a[1] <= 1.6:
        return math.copysign(34.0, shot.passes[0].a[0])
    return None


def _points(shot: _Shot) -> list[tuple[float, float]]:
    return [shot.start] + [pt for p in shot.passes for pt in (p.a, p.b)]


@dataclass
class _Leg:
    """One stretch of the ball's journey, animated in turn."""
    kind: str                                   # pass | attempt | carry | shot
    at: object                                  # s in 0..1 -> (x, y, z)
    dur: float
    by: str = ""


def _legs(shot: _Shot) -> list[_Leg]:
    """The move as consecutive legs: each pass (a carry where the receiver ran
    with it before the next ball), any attempt the ball came back off, then the
    shot."""
    gh = 2.44 * _Pitch.GOAL_Z
    head_z = 1.9 * _Pitch.GOAL_Z
    z0 = head_z if shot.head else (0.9 * _Pitch.GOAL_Z if shot.volley else 0.25)

    def line(a, b, z=0.2):
        return lambda s: (a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s, z)

    def arc(a, b, za, zb, lift):
        return lambda s: (a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s,
                          za + (zb - za) * s + lift * 4 * s * (1 - s))

    legs: list[_Leg] = []
    for n, p in enumerate(shot.passes):
        if legs:
            prev = legs[-1].at(1.0)[:2]
            if math.dist(prev, p.a) > 2.5:
                # The ball coming back out after a stop is quicker than a run.
                legs.append(_Leg("carry", line(prev, p.a),
                                 0.25 if legs[-1].kind == "attempt" else 0.35))
        last = n == len(shot.passes) - 1
        if p.shot:
            # Stopped on its way: it ends at the keeper's hands or a defender's
            # leg, not in the net.
            legs.append(_Leg("attempt", arc(p.a, p.b, 0.25, 0.35 * gh, 0.08 * gh), 0.5, p.by))
            continue
        z_end = z0 if last else 0.2
        reach = math.dist(p.a, p.b)
        lift = 0.55 * gh if p.cross else (0.4 * gh if reach > 25 else 0.05 * gh)
        legs.append(_Leg("pass", arc(p.a, p.b, 0.2, z_end, lift),
                         0.8 if p.cross else (0.75 if reach > 25 else 0.6), p.by))
    if legs and math.dist(legs[-1].at(1.0)[:2], shot.start) > 2.5:
        legs.append(_Leg("carry", line(legs[-1].at(1.0)[:2], shot.start),
                         0.3 if legs[-1].kind == "attempt" else 0.55))

    tx, tz = shot.target[0] * 3.66 * _Pitch.GOAL_X * 0.92, shot.target[1] * gh
    sx0, sy0 = shot.start
    reach = math.hypot(tx - sx0, sy0)
    lift = (0.12 if shot.target[1] < 0.5 else 0.3) * gh + (0.25 * gh if sy0 > 16.5 else 0)
    if reach > 30:              # from distance it is a lob: higher, and longer in the air
        lift = max(lift, min(1.6, 0.012 * reach) * gh)
    flight = 0.75 if reach < 25 else min(1.4, 0.75 + (reach - 25) * 0.012)
    legs.append(_Leg("shot", lambda s: (sx0 + (tx - sx0) * s, sy0 * (1 - s),
                                        z0 + (tz - z0) * s + lift * 4 * s * (1 - s)), flight))
    return legs


# The longest a player keeps the ball between two balls of a move, and the
# longest it waits at the scorer's feet for the shout.
_HOLD, _WAIT = 0.8, 1.5


def _schedule(legs: list[_Leg], lead: float, pass_at: float | None
              ) -> tuple[list[float], list[float]]:
    """When each leg starts and how long it lasts, in seconds relative to the
    impact. The move fills the scene's run-up and ends as the shot lands:
    squeezed when it is long, and when it is short each player keeps the ball
    for a moment before playing it, so the eye can follow it from foot to foot
    — played back to back in the last second, the rest of the run-up showed a
    ball that did not move.

    When the voice names the assister (`pass_at`) the assist leaves his foot
    then — moved up with the balls before it, or held a moment — unless that
    would leave the ball waiting more than a second and a half for the shout: a
    pass named at the start of a long sentence is held back until the shot is
    near."""
    room = max(0.6, lead - 0.4)
    total = sum(leg.dur for leg in legs)
    k = min(1.25, max(0.3, room / total))
    durs = [leg.dur * k for leg in legs]
    # A run with the ball follows the pass it received at once; every other leg
    # starts with a player on the ball.
    held = [i for i, leg in enumerate(legs) if i and leg.kind != "carry"]
    hold = min(_HOLD, max(0.0, room - sum(durs)) / len(held)) if held else 0.0
    starts, t = [0.0] * len(legs), 0.0
    for i in range(len(legs) - 1, -1, -1):
        t -= durs[i]
        starts[i] = t
        if i in held:
            t -= hold
    balls = [i for i, leg in enumerate(legs) if leg.kind in ("pass", "attempt")]
    if pass_at is None or not balls:
        return starts, durs
    ia = balls[-1]
    after = starts[ia + 1] if ia + 1 < len(legs) else 0.0
    want = max(pass_at, after - durs[ia] - _WAIT)
    if want >= starts[ia]:
        # Named a little later than it would be played: it waits for the name,
        # as long as it still arrives before what follows.
        starts[ia] = max(starts[ia], min(want, after - durs[ia]))
        return starts, durs
    # The balls before the assist move up with it, squeezed if the scene has
    # not been open that long.
    earliest = -(lead - 0.35)
    span = starts[ia] - starts[0]
    squeeze = min(1.0, max(0.2, (want - earliest) / span)) if span > 0 else 1.0
    was = starts[ia]
    for i in range(ia):
        starts[i] = want - (was - starts[i]) * squeeze
        durs[i] *= squeeze
    starts[ia] = want
    return starts, durs


def _draw_shot(base: Image.Image, pitch: _Pitch, shot: _Shot, accent, lt: float, it: float,
               legs: list[_Leg], starts: list[float], durs: list[float],
               labels: set[int], zone: bool = True) -> None:
    """The move and the shot on top of a pitch view. `lt` is the time since the
    scene began and `it` the time relative to the impact; `labels` are the legs
    whose passer is named (the rest get their ring only).

    Every ball is a line from the foot that played it to where it was received,
    with an arrowhead, and stays drawn once played, so the whole move can be
    read back at the moment of the goal: a row of faint dots, as it was, could
    not be told from the grass. A run with the ball is a dashed line, an attempt
    that was stopped ends in a cross, and each ball carries its number in the
    move."""
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    appear = _out(_p(lt, 0.15, 0.45))
    if zone and shot.zone == "penalty":
        cx, cy = pitch(0, 11)
        r = pitch.scale(11) * 1.4
        d.ellipse([cx - r, cy - r * .55, cx + r, cy + r * .55],
                  fill=(*accent, int(90 * appear)), outline=(*accent, int(255 * appear)), width=3)
    elif zone and shot.zone in _ZONES:
        (x0, x1, y0, y1), _ = _ZONES[shot.zone]
        # The description's zone is lit only where the strike really sits in
        # it: "more than 35 yards" is a band at 32-36 m, but a goal from the
        # halfway line also reads that way, and the band would mark a place
        # the shot did not come from.
        sx, sy = shot.start
        if x0 - 2 <= sx <= x1 + 2 and y0 - 2 <= sy <= y1 + 2:
            poly = [pitch(x0, y0), pitch(x1, y0), pitch(x1, y1), pitch(x0, y1)]
            d.polygon(poly, fill=(*accent, int(70 * appear)))
            d.line(poly + [poly[0]], fill=(*accent, int(200 * appear)), width=3)

    def visible(x, y):
        return -0.5 <= y <= pitch.ymax + 0.5

    def ease(q):
        return q * q * (3 - 2 * q)

    def path(at, upto, steps=26):
        """The leg up to `upto`, as screen points; the part outside the view is
        left out."""
        out = []
        for i in range(steps + 1):
            x, y, z = at(upto * i / steps)
            if visible(x, y):
                out.append(pitch(x, y, z))
        return out

    def thick(at, s, k):
        return max(5, int(round(pitch.scale(at(s)[1]) * k)))

    def head(pts, size, fill):
        """An arrowhead at the end of a path, pointing the way it was going."""
        (x1, y1), (x0, y0) = pts[-1], pts[max(0, len(pts) - 4)]
        n = math.hypot(x1 - x0, y1 - y0)
        if n < 1:
            return
        ux, uy = (x1 - x0) / n, (y1 - y0) / n
        bx, by = x1 - ux * size * 1.5, y1 - uy * size * 1.5
        d.polygon([(x1 + ux * size * 0.4, y1 + uy * size * 0.4),
                   (bx - uy * size, by + ux * size), (bx + uy * size, by - ux * size)],
                  fill=fill)

    for leg, t0, dur in zip(legs, starts, durs, strict=True):
        q = ease(_p(it, t0, dur))
        if q <= 0:
            continue
        pts = path(leg.at, q)
        if len(pts) < 2:
            continue
        live = q < 1                 # the ball is on this leg right now
        if leg.kind == "carry":
            for k in range(0, len(pts) - 1, 2):
                d.line(pts[k:k + 2], fill=(255, 255, 255, 175), width=4)
            continue
        w = thick(leg.at, q, 0.42 if leg.kind == "shot" else 0.3)
        alpha = 255 if live or leg.kind == "shot" else 205
        d.line(pts, fill=(*INK, 150), width=w + 4, joint="curve")
        d.line(pts, fill=(255, 255, 255, alpha), width=w, joint="curve")
        if not live and leg.kind != "shot":
            if leg.kind == "attempt":
                # Stopped: a cross where the ball was blocked or saved.
                (x1, y1), r = pts[-1], w * 1.9
                for dx in (-1, 1):
                    d.line([(x1 - r, y1 - r * dx), (x1 + r, y1 + r * dx)], fill=(*INK, 200),
                           width=w + 3)
                    d.line([(x1 - r, y1 - r * dx), (x1 + r, y1 + r * dx)], fill=(*RED, 255),
                           width=max(3, w - 1))
            else:
                head(pts, w * 2.1, (255, 255, 255, 255))

    # Who played each ball: a ring where it was played, with its number in the
    # move, and his name beside it (at the frame's edge when it came from
    # beyond the view). A name that would land on another is put under its ring
    # instead, or to one side.
    pop = _back(_p(lt, 0.2, 0.35))
    balls = [i for i, leg in enumerate(legs) if leg.kind in ("pass", "attempt")]
    placed: list[tuple[float, float, float, float]] = []

    # The camera pushes in on the goal by up to a tenth, so what is written near
    # an edge is written inside it by that much.
    edge = base.width * 0.06

    def clear(box):
        return (box[0] >= edge and box[2] <= base.width - edge and box[1] >= 2
                and box[3] <= base.height - 2
                and not any(box[0] < o[2] and o[0] < box[2] and box[1] < o[3] and o[1] < box[3]
                            for o in placed))

    for order, i in enumerate(balls, 1):
        leg = legs[i]
        ax, ay, _ = leg.at(0.0)
        if not visible(ax, ay) and i not in labels:
            continue
        label = _text_sprite(_short_name(leg.by, 12).upper(), "cond", 28, WHITE,
                             stroke=3, stroke_fill=INK) if leg.by and i in labels else None
        pr = 0.0
        if visible(ax, ay):
            px, py = pitch(ax, ay)
            pr = max(13, pitch.scale(ay) * 0.6) * pop
            if pr > 0.5:
                d.ellipse([px - pr, py - pr, px + pr, py + pr], fill=(*INK, 255),
                          outline=accent, width=4)
                if len(balls) >= 3 and pr >= 10:
                    num = _text_sprite(str(order), "cond", max(16, int(pr * 1.25)), WHITE)
                    _blit(layer, num, px, py + 1)
        else:
            s_in = next((k / 40 for k in range(41) if visible(*leg.at(k / 40)[:2])), 1.0)
            px, py = pitch(*leg.at(s_in))
            py = min(py, base.height - 22) - 16
        if label is None or pop <= 0.9:
            continue
        lw, lh = label.width, label.height
        lx = min(max(px, lw / 2 + edge), base.width - lw / 2 - edge)
        spots = [(lx, py - pr - lh / 2 - 2), (lx, py + pr + lh / 2 + 2),
                 (px + pr + lw / 2 + 6, py), (px - pr - lw / 2 - 6, py),
                 (lx, py - pr - lh * 1.5 - 2), (lx, py + pr + lh * 1.5 + 2)]
        boxes = [(x - lw / 2, y - lh / 2 + 4, x + lw / 2, y + lh / 2 - 4) for x, y in spots]
        k = next((n for n, box in enumerate(boxes) if clear(box)), 0)
        placed.append(boxes[k])
        _blit(layer, label, *spots[k])
    sx0, sy0 = shot.start
    if visible(sx0, sy0):
        px, py = pitch(sx0, sy0)
        pr = max(12, pitch.scale(sy0) * 0.62) * pop
        if pr > 0.5:
            d.ellipse([px - pr, py - pr, px + pr, py + pr], fill=accent, outline=WHITE, width=3)

    # The ball: at the first passer's feet, along the leg in play, in the net.
    if it < starts[0]:
        bx, by, bz = legs[0].at(0.0)
    else:
        n = max(i for i, t0 in enumerate(starts) if it >= t0)
        q = 1.0 if it >= 0 and n == len(legs) - 1 else ease(_p(it, starts[n], durs[n]))
        bx, by, bz = legs[n].at(q)
    if visible(bx, by):
        gx, gy = pitch(bx, by, 0)
        shadow_r = max(4, pitch.scale(by) * 0.3)
        d.ellipse([gx - shadow_r, gy - shadow_r * .4, gx + shadow_r, gy + shadow_r * .4],
                  fill=(0, 0, 0, 110))
        cx, cy = pitch(bx, by, bz)
        br = max(12, pitch.scale(by) * 0.6)
        _draw_icon(d, "ball", cx - br, cy - br, 2 * br)
        if it >= 0:
            for k2 in range(3):
                q = _p(it, k2 * 0.12, 0.8)
                if 0 < q < 1:
                    rr = br * (1.2 + 4.5 * q)
                    d.ellipse([cx - rr, cy - rr * .7, cx + rr, cy + rr * .7],
                              outline=(*accent, int(255 * (1 - q))), width=4)
    base.alpha_composite(layer)


def _camera(img: Image.Image, zoom: float, fx: float, fy: float) -> Image.Image:
    """`img` zoomed in by `zoom` with the point (fx, fy) held where it is."""
    if zoom <= 1.002:
        return img
    w, h = img.size
    left, top = fx * (1 - 1 / zoom), fy * (1 - 1 / zoom)
    return img.resize((w, h), Image.BILINEAR, box=(left, top, left + w / zoom, top + h / zoom))


def _shots_cut(legs: list[_Leg]) -> int | None:
    """The leg on which a move from the back last crosses into the attacking
    half — where the camera cuts from the whole pitch to the half — or None."""
    cut = None
    for i, leg in enumerate(legs[:-1]):
        if leg.at(0.0)[1] > _HALF >= leg.at(1.0)[1]:
            cut = i
    return cut


# ── The brand backdrop ───────────────────────────────────────────────────
# White and gold, the logo's two colours; gold listed twice so it leads.
_BOKEH_COLORS = ((255, 255, 255), (212, 175, 80), (212, 175, 80), (238, 208, 132))


def _emblem() -> Image.Image | None:
    """The ball of the brand logo: the logo's left part, up to the first clear
    gap before the wordmark."""
    try:
        logo = Image.open(_LOGO_PATH).convert("RGBA")
    except Exception:  # noqa: BLE001
        return None
    filled = (np.asarray(logo)[..., 3] > 20).any(axis=0)
    started, gap = False, 0
    for x, on in enumerate(filled):
        started = started or bool(on)
        gap = 0 if on else gap + 1
        if started and gap >= 20:
            ball = logo.crop((0, 0, x - gap + 1, logo.height))
            return ball.crop(ball.getbbox())
    return None


class _Bokeh:
    """The brand backdrop: white and gold lights out of focus, rising slowly
    through three depths over the dark navy — small and sharp far away, large
    and soft up close, each depth at its own speed and sway, so the reel has
    depth and keeps moving while a scene holds still. The logo's ball floats
    among them, faint and blurred with its depth, and a large one turns slowly
    at the bottom as a watermark, filling the band the captions leave empty.

    Each depth is drawn once into a tile that wraps vertically; a frame is the
    base, the watermark and three offset pastes, a few milliseconds."""

    # lights: count, radius px, blur px, alpha, rise px/s, sway px;
    # balls: count, size px, opacity
    _LAYERS = ((70, (2.0, 5.0), 0.7, (90, 200), 9.0, 5.0, 0, (0, 0), (0, 0)),
               (28, (8.0, 18.0), 3.2, (60, 150), 20.0, 11.0, 5, (70, 120), (0.18, 0.30)),
               (11, (34.0, 72.0), 10.0, (36, 84), 36.0, 20.0, 4, (170, 250), (0.10, 0.20)))
    _MARGIN = 60
    # The watermark: width (share of the frame), centre height, opacity, turn
    # speed in degrees per second (a full turn in 40 s, counter-clockwise).
    _MARK = (0.62, 0.835, 0.11, 9.0)

    def __init__(self, width: int, height: int, seed: int = 88):
        self.W, self.H = width, height
        rng = random.Random(seed)
        self.ball = _emblem()
        self.base = self._base()
        self.layers = [self._layer(rng, *spec) for spec in self._LAYERS]
        self.mark = None
        if self.ball is not None:
            w = int(width * self._MARK[0])
            mark = self.ball.resize((w, int(self.ball.height * w / self.ball.width)),
                                    Image.LANCZOS).filter(ImageFilter.GaussianBlur(2.5))
            mark.putalpha(mark.getchannel("A").point(lambda v: int(v * self._MARK[2])))
            self.mark = mark

    def _base(self) -> Image.Image:
        W, H = self.W, self.H
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        # Navy, lifted a little behind the headline, darker toward the edges.
        lift = np.exp(-(((xx - W / 2) / (W * 0.75)) ** 2 + ((yy - H * 0.3) / (H * 0.42)) ** 2))
        r = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
        shade = np.clip(1.0 - 0.38 * np.clip(r - 0.45, 0, None), 0.55, 1.0)
        dark, light = np.array(BG, np.float32), np.array((26, 36, 70), np.float32)
        img = (dark + (light - dark) * lift[..., None]) * shade[..., None]
        return Image.fromarray(img.clip(0, 255).astype(np.uint8))

    def _layer(self, rng: random.Random, count: int, radius, blur: float, alpha,
               rise: float, sway: float, balls: int, ball_size, opacity):
        W, H, m = self.W, self.H, self._MARGIN
        size = (W + 2 * m, H)
        # The colour plane sits on a gold-white ground so the blurred edges of a
        # light fade into its own colour, never into black.
        color = Image.new("RGB", size, (238, 214, 160))
        mask = Image.new("L", size, 0)
        dc, dm = ImageDraw.Draw(color), ImageDraw.Draw(mask)
        for _ in range(count):
            r = rng.uniform(*radius)
            x, y = rng.uniform(0, size[0]), rng.uniform(0, H)
            col = rng.choice(_BOKEH_COLORS)
            a = int(rng.uniform(*alpha))
            for yy in (y - H, y, y + H):        # wrap, so the tile scrolls seamlessly
                box = [x - r, yy - r, x + r, yy + r]
                dc.ellipse(box, fill=col)
                dm.ellipse(box, fill=a)
                if r > 20:                       # a lens's bokeh: a brighter rim
                    dm.ellipse(box, outline=min(255, int(a * 1.6)),
                               width=max(2, int(r * 0.07)))
        for _ in range(balls if self.ball is not None else 0):
            side = int(rng.uniform(*ball_size))
            ball = self.ball.resize((side, int(self.ball.height * side / self.ball.width)),
                                    Image.LANCZOS).rotate(rng.uniform(0, 360), expand=True,
                                                          resample=Image.BICUBIC)
            shape = ball.getchannel("A")
            level = Image.new("L", ball.size, int(255 * rng.uniform(*opacity)))
            x, y = rng.uniform(0, size[0] - ball.width), rng.uniform(0, H)
            for yy in (y - H, y, y + H):
                at = (int(x), int(yy - ball.height / 2))
                color.paste(ball.convert("RGB"), at, shape)
                mask.paste(level, at, shape)
        if blur:
            color = color.filter(ImageFilter.GaussianBlur(blur))
            mask = mask.filter(ImageFilter.GaussianBlur(blur))
        tile = color.convert("RGBA")
        tile.putalpha(mask)
        tall = Image.new("RGBA", (size[0], 2 * H), (0, 0, 0, 0))
        tall.paste(tile, (0, 0))
        tall.paste(tile, (0, H))
        return tall, rise, sway

    def frame(self, t: float, dx: float = 0.0, dy: float = 0.0, mark: bool = True
              ) -> Image.Image:
        img = self.base.copy()
        if mark and self.mark is not None:
            mark = self.mark.rotate(self._MARK[3] * t, resample=Image.BILINEAR)
            img.paste(mark, (int((self.W - mark.width) / 2 + dx * 0.2),
                             int(self.H * self._MARK[1] - mark.height / 2 + dy * 0.2)), mark)
        for k, (tall, rise, sway) in enumerate(self.layers):
            depth = (k + 1) / len(self.layers)  # near lights follow a shake more
            x = self._MARGIN + sway * math.sin(t * (0.33 + 0.14 * k) + 1.7 * k) + dx * depth
            y = min(max((rise * t) % self.H + dy * depth, 0.0), float(self.H))
            img.paste(tall, (-int(round(x)), -int(round(y))), tall)
        return img


# ── Scenes ───────────────────────────────────────────────────────────────
class ReelRenderer:
    """make_frame(t) for a whole match reel, given its scenes."""

    def __init__(self, match: Match, scenes: list[Scene], width: int, height: int,
                 total: float, backdrop: str | None = None,
                 table: list[dict] | None = None, geometry: dict[int, dict] | None = None):
        self.m = match
        self.scenes = scenes
        self.W, self.H = width, height
        self.total = max(total, 0.1)
        self.table = table or []
        self.geometry = geometry or {}
        self.home_acc, self.away_acc = side_accents(match)
        self.events = events_in_order(match)
        self.scores = running_scores(match, self.events)
        self.mvp = mvp_of(match)
        self._mvp_band: Image.Image | None = None
        self._load_backdrop(backdrop)
        self._load_logo()
        yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
        r = np.sqrt(((xx - width / 2) / (width / 2)) ** 2 + ((yy - height / 2) / (height / 2)) ** 2)
        self._edges = np.clip((r - 0.55) / 0.6, 0.0, 1.0) ** 1.6
        self._settled: tuple[int, Image.Image] | None = None
        self._steady = False        # the running score is already up (see make_frame)
        self._follow_y = self.Y(0.56)
        self._pitch_cache: dict[int | str, tuple] = {}

    # -- geometry helpers --
    def X(self, f: float) -> int:
        return int(self.W * f)

    def Y(self, f: float) -> int:
        return int(self.H * f)

    def acc(self, team: str | None):
        return self.away_acc if side_of(self.m, team or "") == self.m.away else self.home_acc

    def _goal_side(self, g: Goal) -> str | None:
        """The side a goal counts for; for an own goal that is the side the
        feed files it under (see scoreline), when the goals add up."""
        return credited_side(self.m, g) or side_of(self.m, g.team)

    # -- static resources --
    def _load_backdrop(self, path: str | None) -> None:
        """The crowd photo when one is given (REEL_BACKGROUND=crowd), slowly
        pushed in; otherwise the brand's white and gold lights."""
        self._bokeh = None if path else _Bokeh(self.W, self.H)
        W, H = self.W, self.H
        bw, bh = int(W * 1.16), int(H * 1.16)
        img = None
        if path:
            try:
                img = Image.open(path).convert("RGB")
                # Cover-fit, then darken for legibility (as the old screen did).
                scale = max(bw / img.width, bh / img.height)
                img = img.resize((int(img.width * scale) + 1, int(img.height * scale) + 1),
                                 Image.LANCZOS)
                left, top = (img.width - bw) // 2, (img.height - bh) // 2
                img = img.crop((left, top, left + bw, top + bh))
                img = ImageEnhance.Brightness(img).enhance(0.36)
            except Exception:  # noqa: BLE001
                img = None
        if img is None:
            img = Image.new("RGB", (bw, bh), BG)
        # Vignette: darker toward the edges, so the eye lands on the middle.
        yy, xx = np.mgrid[0:bh, 0:bw]
        r = np.sqrt(((xx - bw / 2) / (bw / 2)) ** 2 + ((yy - bh / 2) / (bh / 2)) ** 2)
        shade = np.clip(1.0 - 0.45 * np.clip(r - 0.35, 0, None), 0.45, 1.0)
        arr = (np.asarray(img).astype(np.float32) * shade[..., None]).astype(np.uint8)
        self._bg = Image.fromarray(arr)

    def _load_logo(self) -> None:
        self._logos: list[Image.Image] = []
        try:
            logo = Image.open(_LOGO_PATH).convert("RGBA")
        except Exception:  # noqa: BLE001
            return
        w = self.X(_LOGO_W)
        logo = logo.resize((w, max(1, int(logo.height * w / logo.width))), Image.LANCZOS)
        # A gentle breathing glow, pre-rendered in 24 phases.
        for i in range(24):
            wave = 0.5 + 0.5 * math.sin(2 * math.pi * i / 24)
            frame = ImageEnhance.Brightness(logo).enhance(0.92 + 0.26 * wave)
            s = 1.0 + 0.04 * wave
            self._logos.append(frame.resize((int(logo.width * s), int(logo.height * s)),
                                            Image.BILINEAR))

    def thumbnail(self) -> Image.Image:
        """The Short's cover: the result at a glance — the tag, both crests
        either side of a big score, the names, competition and date — with the
        logo's ball centred below, over the brand backdrop. Uploaded as the
        video's thumbnail, because the frame YouTube picks on its own can land
        mid-transition on any card of the match."""
        m, W, H = self.m, self.W, self.H
        img = (_Bokeh(W, H).frame(2.0, mark=False) if self._bokeh is not None
               else self._crowd_frame(0.0, 0.0, 0.0)).convert("RGBA")
        if self._logos:
            logo = self._logos[0]
            big = logo.resize((int(W * 0.42), int(logo.height * W * 0.42 / logo.width)),
                              Image.LANCZOS)
            _blit(img, big, W / 2, self.Y(0.128))
        tag, tag_col = self._hook_tag()
        _blit(img, _pill_sprite(tag, "head", _fit(tag, "head", 86, W * 0.84 - 88), INK,
                                (*tag_col, 255), pad_x=44, pad_y=14),
              W / 2, self.Y(0.215))
        cy, size = self.Y(0.37), int(W * 0.27)
        for team, url, accent, fx in ((m.home, m.home_logo, self.home_acc, 0.21),
                                      (m.away, m.away_logo, self.away_acc, 0.79)):
            _blit(img, _crest_sprite(url, size, team, accent), self.X(fx), cy)
            f = _font("cond", 54)
            for k, line in enumerate(_wrap(team.upper(), f, W * 0.34)):
                _blit(img, _text_sprite(line, "cond", 54, WHITE, shadow=True),
                      self.X(fx), cy + size / 2 + 48 + k * 56)
        dash = Image.new("RGBA", (54, 18), (0, 0, 0, 0))
        ImageDraw.Draw(dash).rounded_rectangle([0, 0, 53, 17], radius=9, fill=WHITE)
        # room, here and in every scene: the gap between the two crests' boxes
        # less 0.035 W of air on each side, so a long score never touches one.
        _scoreline(img, m.home_goals or 0, m.away_goals or 0, W / 2, cy, size=230,
                   offset=W * 0.09, room=W * 0.51 - size, dash=dash,
                   stroke=8, stroke_fill=INK, shadow=True)
        if after := self._after_score():
            _blit(img, _text_sprite(after, "cond", 54, GOLD, shadow=True), W / 2, cy + 152)
        info = [competitions.name_es(m.competition).upper()]
        stage = _STAGE_ES.get(m.round or "")
        if stage:
            info.append(stage)
        if m.date:
            y_, mo, d_ = (m.date[:10].split("-") + ["", "", ""])[:3]
            info.append(f"{d_}/{mo}/{y_}")
        line = "  ·  ".join(x for x in info if x)
        if line:
            _blit(img, _text_sprite(line, "cond", 50, MUTED), W / 2, self.Y(0.548))
        ball = _emblem()
        if ball is not None:
            w = int(W * 0.40)
            ball = ball.resize((w, int(ball.height * w / ball.width)), Image.LANCZOS)
            glow = Image.new("RGBA", (w + 240, w + 240), (0, 0, 0, 0))
            ImageDraw.Draw(glow).ellipse([60, 60, w + 180, w + 180], fill=(*GOLD, 95))
            glow = glow.filter(ImageFilter.GaussianBlur(46))
            _blit(img, glow, W / 2, self.Y(0.765))
            _blit(img, ball, W / 2, self.Y(0.765))
        return img.convert("RGB")

    # -- per frame --
    def _scene_at(self, t: float) -> int:
        for i in range(len(self.scenes) - 1, -1, -1):
            if t >= self.scenes[i].start:
                return i
        return 0

    def _shake(self, t: float) -> tuple[float, float]:
        for sc in self.scenes:
            post = (sc.kind == "miss" and sc.event.outcome == "woodwork") or sc.kind == "woodwork"
            hit = sc.impact if sc.kind in ("goal", "card") or post else None
            if hit is not None and 0 <= t - hit < 0.35:
                k = (1 - (t - hit) / 0.35) * 14
                return k * math.sin(t * 95), k * math.cos(t * 77)
        return 0.0, 0.0

    def make_frame(self, t: float) -> np.ndarray:
        i = self._scene_at(t)
        sc = self.scenes[i]
        dx, dy = self._shake(t)
        if self._bokeh is not None:
            frame = self._bokeh.frame(t, dx, dy)
        else:
            frame = self._crowd_frame(t, dx, dy)
        # The running score stays put from one scene of the match to the next:
        # it does not slide in again on every booking and every change.
        self._steady = i > 0 and sc.kind in _SCORED and self.scenes[i - 1].kind in _SCORED
        overlay = self._overlay(i, sc, t)
        # A scene leaves before the next arrives: it fades in its last instants,
        # so the cut is not one picture replaced by another.
        leaving = _p(t, sc.end - _EXIT, _EXIT) if i < len(self.scenes) - 1 else 0.0
        if leaving > 0:
            keep = 1 - 0.85 * leaving * leaving
            mask = overlay.getchannel("A").point(lambda a: int(a * keep))
            frame.paste(overlay, (int(dx * 0.5), int(dy * 0.5)), mask)
            if sc.kind in _SCORED and self.scenes[i + 1].kind in _SCORED:
                self._steady = True
                bug = Image.new("RGBA", frame.size, (0, 0, 0, 0))
                landed = sc.kind == "goal" and sc.impact is not None and t >= sc.impact
                self._scorebug(bug, sc.score_after if landed else sc.score_before, 9.0)
                frame.paste(bug, (int(dx * 0.5), int(dy * 0.5)), bug)
        else:
            frame.paste(overlay, (int(dx * 0.5), int(dy * 0.5)), overlay)
        self._live(frame, sc, t)
        self._wipe(frame, i, t)
        return self._finish(frame, t)

    def _crowd_frame(self, t: float, dx: float, dy: float) -> Image.Image:
        # A slow push-in across the whole reel with a slight drift, so the
        # crowd never sits still; the window stays inside the oversized image.
        z = 1.0 + 0.09 * (t / self.total)
        bw, bh = self._bg.size
        ww, wh = self.W * 1.08 / z, self.H * 1.08 / z
        cx = bw / 2 + bw * 0.012 * math.sin(t / self.total * math.pi) + dx
        cy = bh / 2 - bh * 0.012 * (t / self.total) + dy
        cx = min(max(cx, ww / 2), bw - ww / 2)
        cy = min(max(cy, wh / 2), bh - wh / 2)
        box = (cx - ww / 2, cy - wh / 2, cx + ww / 2, cy + wh / 2)
        return self._bg.resize((self.W, self.H), Image.BILINEAR, box=box)

    def _finish(self, frame: Image.Image, t: float) -> np.ndarray:
        """The frame as an array, with the goal flash and the red glow on top."""
        arr = np.asarray(frame)
        flash, color = self._flash(t)
        if flash > 0:
            arr = (arr.astype(np.float32) * (1 - flash)
                   + np.array(color, np.float32) * flash).astype(np.uint8)
        glow = self._red_glow(t)
        if glow > 0:
            a = (self._edges * glow)[..., None]
            arr = (arr.astype(np.float32) * (1 - a) + np.array(RED, np.float32) * a
                   ).astype(np.uint8)
        return arr

    def _flash(self, t: float) -> tuple[float, tuple]:
        """A white flash as a goal goes in, a red one as a red card comes out."""
        for sc in self.scenes:
            if sc.impact is None or not 0 <= t - sc.impact < 0.25:
                continue
            if sc.kind == "goal" and t - sc.impact < 0.2:
                return 0.42 * (1 - (t - sc.impact) / 0.2), (255, 255, 255)
            if sc.kind == "card":
                return 0.5 * (1 - (t - sc.impact) / 0.25), (235, 30, 30)
        return 0.0, (0, 0, 0)

    def _red_glow(self, t: float) -> float:
        """The screen's edges burn red for a moment after a sending-off."""
        for sc in self.scenes:
            if sc.kind == "card" and sc.impact is not None and 0 <= t - sc.impact < 0.9:
                q = (t - sc.impact) / 0.9
                return 0.75 * (1 - q) ** 1.5
        return 0.0

    def _wipe(self, frame: Image.Image, i: int, t: float) -> None:
        """The brand's colours sweep across as a scene changes: a wide gold
        band and a thin white one behind it. Team colours stay on the scenes
        themselves; the cut between them belongs to the channel."""
        if i == 0 or soft_cut(self.scenes[i - 1], self.scenes[i]):
            return
        q = _p(t, self.scenes[i].start, 0.3)
        if not 0 < q < 1:
            return
        d = ImageDraw.Draw(frame, "RGBA")
        W, H = self.W, self.H
        x = -W * 0.6 + q * W * 2.2
        for off, width, color, alpha in ((0, W * 0.32, GOLD, 165),
                                         (W * 0.36, W * 0.05, WHITE, 215)):
            xa = x - off
            d.polygon([(xa, 0), (xa + width, 0), (xa + width - W * 0.5, H), (xa - W * 0.5, H)],
                      fill=(*color, alpha))

    def _live(self, frame: Image.Image, sc: Scene, t: float) -> None:
        """Things that keep moving after a scene settles: the logo's breathing
        and the follow button's pulse."""
        if self._logos:
            logo = self._logos[int(t / 2.4 * 24) % 24]
            frame.paste(logo, ((self.W - logo.width) // 2, self.Y(_LOGO_TOP)), logo)
        if sc.kind == "outro":
            lt = t - sc.start
            # The word on YouTube's own button: "follow" is another platform's.
            pill = _pill_sprite("SUSCRÍBETE", "cond", 58, WHITE, (*FOLLOW_RED, 255),
                                pad_x=34, pad_y=14, icon="bell")
            pop = _back(_p(lt, 0.7, 0.4))
            beat = 1.0 + 0.045 * max(0.0, math.sin((lt - 1.1) * 5.0)) if lt > 1.1 else 1.0
            layer = Image.new("RGBA", (self.W, int(pill.height * 1.4)), (0, 0, 0, 0))
            _blit(layer, pill, self.W / 2, layer.height / 2, alpha=min(1.0, pop * 1.5),
                  scale=pop * beat)
            frame.paste(layer, (0, self._follow_y - layer.height // 2), layer)

    def _overlay(self, i: int, sc: Scene, t: float) -> Image.Image:
        lt = t - sc.start
        settle = self._settle_time(sc)
        if lt >= settle:
            if self._settled is not None and self._settled[0] == i:
                return self._settled[1]
            img = self._draw(sc, settle)
            self._settled = (i, img)
            return img
        return self._draw(sc, lt)

    def _settle_time(self, sc: Scene) -> float:
        if sc.kind in ("goal", "card", "miss", "woodwork") and sc.impact is not None:
            return sc.impact - sc.start + 1.2
        if sc.kind == "shootout":
            return self._kick_times(sc)[-1] + 0.6 if self.m.shootout else 1.0
        if sc.kind == "lineup":
            called = [t for t in sc.named if t is not None]
            return max([1.6, *(t - sc.start + _XI_LIGHT + 0.1 for t in called)])
        if sc.kind == "sub":
            return 0.8 + 0.12 * len(sc.event.subs)
        if sc.kind == "final" and self.mvp is not None:
            return max(2.6, self._mvp_in(sc) + 0.6)
        return {"hook": 1.4, "card": 0.9, "final": 2.6, "outro": 1.6}.get(sc.kind, 1.0)

    def _draw(self, sc: Scene, lt: float) -> Image.Image:
        img = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        if sc.kind == "hook":
            self._hook(img, lt)
        elif sc.kind == "goal":
            self._goal(img, sc, lt)
        elif sc.kind == "card":
            self._card(img, sc, lt)
        elif sc.kind == "lineup":
            self._lineup(img, sc.lineup, lt, [t and t - sc.start for t in sc.named])
        elif sc.kind == "sub":
            self._subs(img, sc, lt)
        elif sc.kind == "miss":
            self._miss(img, sc, lt)
        elif sc.kind == "woodwork":
            self._woodwork(img, sc, lt)
        elif sc.kind == "shootout":
            self._shootout(img, sc, lt)
        elif sc.kind == "final":
            self._final(img, sc, lt)
        else:
            self._outro(img, lt)
        return img

    # -- shared pieces --
    def _scorebug(self, img: Image.Image, score: tuple[int, int] | None, lt: float,
                  pop: float = 1.0) -> None:
        """Compact running score under the logo: crest ABR 1 – 0 ABR crest."""
        W = self.W
        w, h = int(W * 0.86), self.Y(_BUG_H)
        y = self.Y(_BUG_TOP)
        slide = 1.0 if self._steady else _out(_p(lt, 0.0, 0.35))
        cy = y + h / 2 - (1 - slide) * h * 0.6
        bug = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(bug)
        d.rounded_rectangle([0, 0, w - 1, h - 1], radius=h // 2, fill=(8, 12, 24, 220),
                            outline=EDGE, width=2)
        d.rounded_rectangle([16, h * .22, 23, h * .78], radius=3, fill=self.home_acc)
        d.rounded_rectangle([w - 24, h * .22, w - 17, h * .78], radius=3, fill=self.away_acc)
        cs = int(h * 0.72)
        hc = _crest_sprite(self.m.home_logo, cs, self.m.home, self.home_acc)
        ac = _crest_sprite(self.m.away_logo, cs, self.m.away, self.away_acc)
        _blit(bug, hc, 26 + cs / 2, h / 2)
        _blit(bug, ac, w - 26 - cs / 2, h / 2)
        abbr = int(h * 0.52)
        _blit(bug, _text_sprite(_team_abbr(self.m.home), "cond", abbr, WHITE),
              40 + cs, h / 2 + 2, anchor="l")
        _blit(bug, _text_sprite(_team_abbr(self.m.away), "cond", abbr, WHITE),
              w - 40 - cs, h / 2 + 2, anchor="r")
        box_w = int(w * 0.27)
        bx0 = (w - box_w) // 2
        if score is not None:
            d.rounded_rectangle([bx0, 6, bx0 + box_w, h - 7], radius=(h - 13) // 2,
                                fill=(255, 255, 255, 235))
            dash = Image.new("RGBA", (18, 6), (0, 0, 0, 0))
            ImageDraw.Draw(dash).rounded_rectangle([0, 0, 17, 5], radius=3, fill=INK)
            _scoreline(bug, score[0], score[1], w / 2, h / 2, size=int(h * 0.62),
                       offset=box_w * 0.25, room=box_w - 20, dash=dash, fills=(INK, INK),
                       scale=pop)
        _blit(img, bug, W / 2, cy, alpha=slide)

    def _headline(self, img: Image.Image, text: str, color, lt: float, *,
                  size: int = 150, pop_at: float = 0.0) -> None:
        q = _p(lt, pop_at, 0.28)
        if q <= 0:
            return
        size = _fit(text, "head", size, self.W * 0.9)
        spr = _text_sprite(text, "head", size, WHITE, stroke=7, stroke_fill=color, shadow=True)
        _blit(img, spr, self.W / 2, self.Y(_HEAD_Y), alpha=min(1.0, q * 2),
              scale=1.0 + 0.45 * (1 - _back(q)))

    def _names(self, img: Image.Image, name: str, sub: str, color, lt: float) -> None:
        a = _out(_p(lt, 0.12, 0.35))
        size = _fit(name.upper(), "cond", 74, self.W * 0.9)
        _blit(img, _text_sprite(name.upper(), "cond", size, WHITE, shadow=True),
              self.W / 2 + (1 - a) * 80, self.Y(_NAME_Y), alpha=a)
        b = _out(_p(lt, 0.22, 0.35))
        size = _fit(sub.upper(), "cond", 40, self.W * 0.9)
        _blit(img, _text_sprite(sub.upper(), "cond", size, color),
              self.W / 2 - (1 - b) * 80, self.Y(_TEAM_Y), alpha=b)

    def _panel(self, img: Image.Image, lt: float, top: float = _PANEL_TOP,
               bottom: float = _PANEL_BOTTOM) -> tuple[int, int, int, int]:
        x0, x1 = self.X(0.045), self.X(0.955)
        y0, y1 = self.Y(top), self.Y(bottom)
        a = _out(_p(lt, 0.05, 0.35))
        _blit(img, _panel_sprite(x1 - x0, y1 - y0), (x0 + x1) / 2,
              (y0 + y1) / 2 + (1 - a) * 60, alpha=a)
        return x0, y0, x1, y1

    def _chip_layout(self, rows: list[list[str]]) -> list[list[str]]:
        """All the labels on one row when they fit the width, else as given."""
        flat = [lab for row in rows for lab in row]
        f = _font("cond", 32)
        width = sum(f.getlength(lab.upper()) + 36 for lab in flat) + 12 * (len(flat) - 1)
        return [flat] if flat and width <= self.W * 0.88 else [r for r in rows if r]

    def _chips(self, img: Image.Image, rows: list[list[str]], cy: float, lt: float,
               start: float, color) -> None:
        """Rows of pill labels, centred, the first row centred on y = cy."""
        gap = 12
        k = 0
        for r, labels in enumerate(row for row in rows if row):
            row = [_pill_sprite(lab.upper(), "cond", 32, WHITE, (*_mix(color, INK, 0.62), 255),
                                outline=(*color, 255), pad_x=18, pad_y=8) for lab in labels]
            total = sum(s.width for s in row) + gap * (len(row) - 1)
            x = (self.W - total) / 2
            y = cy + r * (row[0].height + 8)
            for s in row:
                a = _out(_p(lt, start + 0.08 * k, 0.3))
                _blit(img, s, x + s.width / 2, y + (1 - a) * 20, alpha=a)
                x += s.width + gap
                k += 1

    # -- hook --
    def _hook_tag(self) -> tuple[str, tuple]:
        m = self.m
        h, a = m.home_goals or 0, m.away_goals or 0
        winner_acc = self.home_acc if h > a else self.away_acc
        if m.went_to_penalties and m.home_pens != m.away_pens:
            # Who went through, from the first frame: "¡A PENALTIS!" over a 1-1
            # read as a draw (Antequera CF 1-1 Villarreal, won 4-2 on penalties).
            from .lineup_speech import _of_team
            winner = m.home if m.home_pens > m.away_pens else m.away
            of = _of_team(winner)
            who = ("el " + of[4:] if of.startswith("del ") else of[3:]).upper()
            acc = self.home_acc if winner == m.home else self.away_acc
            return (f"¡{who}, CAMPEÓN!" if (m.round or "") == "final"
                    else f"¡PASA {who}!"), acc
        if m.home_pens is not None or m.status == "PEN":
            return "¡A PENALTIS!", GOLD
        if h == a:
            return "¡EMPATE!", WHITE
        from .narrator import _was_comeback
        if _was_comeback(m):
            return "¡REMONTADA!", winner_acc
        late = self._late_winner()
        if late:
            return "¡AGÓNICO!", winner_acc
        if abs(h - a) >= 3:
            return "¡GOLEADA!", winner_acc
        return "¡VICTORIA!", winner_acc

    def _after_score(self) -> str:
        """What the score alone does not say: the shoot-out, or extra time."""
        m = self.m
        if m.went_to_penalties:
            return f"PENALTIS  {m.home_pens}-{m.away_pens}"
        return "TRAS LA PRÓRROGA" if m.status == "AET" else ""

    def _late_winner(self) -> bool:
        """True when the winner took the lead for good at 85' or later."""
        if self.scores is None:
            return False
        h, a = self.m.home_goals or 0, self.m.away_goals or 0
        home_won = h > a
        decisive = None
        for (kind, ev), (before, after) in zip(self.events, self.scores, strict=True):
            if kind != "goal":
                continue
            ahead_before = before[0] > before[1] if home_won else before[1] > before[0]
            ahead_after = after[0] > after[1] if home_won else after[1] > after[0]
            if ahead_after and not ahead_before:
                decisive = ev
        return decisive is not None and minute_num(decisive.minute) >= 85

    def _hook(self, img: Image.Image, lt: float) -> None:
        m, W = self.m, self.W
        tag, tag_col = self._hook_tag()
        q = _back(_p(lt, 0.35, 0.35))
        pill = _pill_sprite(tag, "head", _fit(tag, "head", 66, W * 0.86 - 68), INK,
                            (*tag_col, 255), pad_x=34, pad_y=12)
        _blit(img, pill, W / 2, self.Y(0.145), alpha=min(1.0, q * 1.5), scale=q)

        cy = self.Y(0.245)
        size = int(W * 0.24)
        for team, url, accent, fx, delay in ((m.home, m.home_logo, self.home_acc, 0.2, 0.0),
                                             (m.away, m.away_logo, self.away_acc, 0.8, 0.08)):
            a = _out(_p(lt, delay, 0.4))
            spr = _crest_sprite(url, size, team, accent)
            off = (1 - a) * W * 0.25 * (-1 if fx < 0.5 else 1)
            _blit(img, spr, self.X(fx) + off, cy, alpha=a)
            f = _font("cond", 44)
            for k, line in enumerate(_wrap(team.upper(), f, W * 0.36)):
                _blit(img, _text_sprite(line, "cond", 44, WHITE, shadow=True),
                      self.X(fx) + off, cy + size / 2 + 40 + k * 46, alpha=a)

        s = _p(lt, 0.1, 0.32)
        if s > 0:
            dash = Image.new("RGBA", (40, 14), (0, 0, 0, 0))
            ImageDraw.Draw(dash).rounded_rectangle([0, 0, 39, 13], radius=6, fill=WHITE)
            _scoreline(img, m.home_goals or 0, m.away_goals or 0, W / 2, cy, size=190,
                       offset=W * 0.085, room=W * 0.53 - size, dash=dash,
                       alpha=min(1.0, s * 2), scale=1.0 + 0.7 * (1 - _out(s)),
                       stroke=6, stroke_fill=INK, shadow=True)
            if after := self._after_score():
                _blit(img, _text_sprite(after, "cond", 46, GOLD, shadow=True), W / 2,
                      cy + 128, alpha=min(1.0, s * 2))

        info = [competitions.name_es(m.competition).upper()]
        stage = _STAGE_ES.get(m.round or "")
        if stage:
            info.append(stage)
        if m.date:
            y_, mo, d_ = (m.date[:10].split("-") + ["", "", ""])[:3]
            info.append(f"{d_}/{mo}/{y_}")
        line = "  ·  ".join(x for x in info if x)
        a = _out(_p(lt, 0.5, 0.4))
        if line:
            _blit(img, _text_sprite(line, "cond", 40, MUTED), W / 2, self.Y(0.405), alpha=a)

        chips = []
        goals = len(m.goals) or (m.home_goals or 0) + (m.away_goals or 0)
        if goals:
            chips.append((f"{goals} {'GOL' if goals == 1 else 'GOLES'}", "ball"))
        yellows = sum(1 for c in m.cards if c.color == "Yellow")
        reds = sum(1 for c in m.cards if c.color == "Red")
        if yellows:
            chips.append((f"{yellows} {'AMARILLA' if yellows == 1 else 'AMARILLAS'}", "yellow"))
        if reds:
            chips.append((f"{reds} {'ROJA' if reds == 1 else 'ROJAS'}", "red"))
        sprites = [_pill_sprite(text, "cond", 38, WHITE, (12, 18, 34, 225), outline=EDGE,
                                pad_x=20, pad_y=10, icon=icon) for text, icon in chips]
        if sprites:
            gap = 14
            total = sum(s.width for s in sprites) + gap * (len(sprites) - 1)
            x = (W - total) / 2
            for k, spr in enumerate(sprites):
                a = _out(_p(lt, 0.7 + 0.1 * k, 0.35))
                _blit(img, spr, x + spr.width / 2, self.Y(0.462) + (1 - a) * 24, alpha=a)
                x += spr.width + gap

    # -- starting elevens --
    def _lineup(self, img: Image.Image, xi: Lineup, lt: float,
                named: list[float | None] = ()) -> None:
        """One side's eleven on a whole pitch, attacking up the screen: a shirt
        per player with his number and his name, where his position in the
        formation puts him. Without a reported formation the same pitch says the
        places are only approximate, because they are. `named` is when the voice
        calls each player, in seconds of the scene: all eleven stand there from
        the start, faint, and each lights up at his name."""
        color = self.acc(xi.team)
        url = self.m.away_logo if side_of(self.m, xi.team) == self.m.away else self.m.home_logo
        a = _out(_p(lt, 0.0, 0.35))
        crest = 92
        size = _fit(xi.team.upper(), "cond", 78, self.W * 0.70)
        name = _text_sprite(xi.team.upper(), "cond", size, WHITE, shadow=True)
        x = (self.W - crest - 18 - name.width) / 2
        y = self.Y(_XI_NAME_Y)
        _blit(img, _crest_sprite(url, crest, xi.team, color), x + crest / 2 - (1 - a) * 60, y,
              alpha=a)
        _blit(img, name, x + crest + 18 + (1 - a) * 60, y + 4, alpha=a, anchor="l")
        q = _back(_p(lt, 0.15, 0.35))
        formation = formation_label(xi.formation)
        tag = f"ONCE INICIAL  ·  {formation}" if formation else "ONCE INICIAL"
        _blit(img, _pill_sprite(tag, "cond", 42, INK, (*GOLD, 255), pad_x=26, pad_y=8),
              self.W / 2, self.Y(_XI_TAG_Y), alpha=min(1.0, q * 1.5), scale=q)

        x0, y0, x1, y1 = self._panel(img, lt, top=_XI_PANEL_TOP, bottom=_GOAL_PANEL_BOTTOM)
        w, h = x1 - x0 - 20, y1 - y0 - 20
        base, pitch, mask = self._xi_pitch((w, h))
        view = Image.new("RGBA", base.size, (0, 0, 0, 0))
        view.paste(base, (0, 0), mask)
        rise = (1 - _out(_p(lt, 0.05, 0.35))) * 60
        _blit(img, view, (x0 + x1) / 2, (y0 + y1) / 2 + rise, alpha=_out(_p(lt, 0.05, 0.35)))

        keeper = keeper_of(xi)
        slots, shirt, size = self._xi_slots(xi, pitch, w, h)
        for k, (p, px, py, room) in enumerate(slots):
            q = _back(_p(lt, 0.30 + 0.04 * k, 0.32))
            if q <= 0.02:
                continue
            at = named[k] if k < len(named) else None
            lit = 1.0 if at is None else _p(lt, at, _XI_LIGHT)
            alpha = _XI_WAITING + (1 - _XI_WAITING) * lit
            # A nudge as he is called, gone by the time he is fully lit.
            grow = q * (1 + 0.16 * math.sin(math.pi * lit)) if at is not None else q
            px, py = x0 + 10 + px, y0 + 10 + py
            kit = KEEPER if p is keeper else color
            _blit(img, _shirt_sprite(p.number, kit, shirt), px, py,
                  alpha=min(1.0, q * 1.5) * alpha, scale=grow)
            label, fits = _fit_name(p.label or p.name, "cond", size, room)
            plate = _pill_sprite(label, "cond", fits, WHITE, (8, 12, 24, 178), pad_x=11, pad_y=2)
            _blit(img, plate, px, py + shirt * 0.5 + plate.height * 0.5 + 2,
                  alpha=min(1.0, q) * alpha)
        if not sides_known(xi):
            _blit(img, _text_sprite("Posiciones orientativas", "cond", 28, (214, 226, 220)),
                  x0 + 32, y0 + 36, alpha=0.9 * _out(_p(lt, 0.6, 0.4)), anchor="l")
        elif any(t is not None for t in named):
            # The line being read out, named in the corner as the voice gets to
            # it: thirteen seconds of an eleven are otherwise one still picture.
            from .lineup_speech import LINE_SHOWN, lines_of
            called = dict(zip(map(id, xi.players), named, strict=False))
            reached = sorted((min(times), line) for line, who in lines_of(xi)
                             if (times := [called[id(p)] for p in who
                                           if called.get(id(p)) is not None]))
            now = [(at, line) for at, line in reached if lt >= at - 0.3]
            if now:
                at, line = now[-1]
                q = _back(_p(lt, at - 0.3, 0.3))
                _blit(img, _pill_sprite(LINE_SHOWN[line], "cond", 30, INK, (*GOLD, 255),
                                        pad_x=16, pad_y=6),
                      x0 + 26, y0 + 40, alpha=min(1.0, q * 1.5), scale=0.8 + 0.2 * q, anchor="l")

    def _xi_slots(self, xi: Lineup, pitch, w: int, h: int):
        """Where each player of an eleven stands on its pitch, worked out once:
        ([(player, x, y, room for his name)], shirt width, name size)."""
        key = f"xi-{id(xi)}"
        if key in self._pitch_cache:
            return self._pitch_cache[key]
        # Lines evenly spaced from the goal they defend to the edge of the other
        # box: the shirt and, under it, the name on a dark plate, because the
        # lines of the pitch run straight through the text otherwise.
        top, bottom = pitch(0, 13.0)[1], h - 14
        gap = (bottom - top) / len(xi.rows)
        shirt = int(min(104, gap * 0.56))
        text = int(min(36, gap * 0.22))
        # formations.py knows how each line is spread. An approximate layout
        # claims nothing of the sort: its rows are straight and evenly filled.
        if xi.formation:
            sizes = [len(row) for row in xi.rows[1:]]
            lines = [[(0.0, 0.0)]] + [spots(shape, n) for shape, n in
                                      zip(shapes_of(xi.formation, sizes), sizes, strict=True)]
        else:
            halves = [{1: 0.0, 2: 11.0, 3: 20.0, 4: 26.5}.get(len(row), 28.0) for row in xi.rows]
            lines = [[(half * (2 * i / (len(row) - 1) - 1) if half else 0.0, 0.0)
                      for i in range(len(row))]
                     for row, half in zip(xi.rows, halves, strict=True)]
        slots = []
        for r, (row, line) in enumerate(zip(xi.rows, lines, strict=True)):
            base = bottom - gap * (r + 1) + shirt / 2
            for i, (p, (across, ahead)) in enumerate(zip(row, line, strict=True)):
                sy = base - ahead * gap
                # How wide the pitch is at that height on the screen.
                depth = next(d for d in range(105, -1, -1) if pitch(0, d)[1] <= sy or d == 0)
                step = min((abs(across - x) for k, (x, _) in enumerate(line) if k != i),
                           default=30.0)
                room = min(pitch.scale(depth) * step - 26, w * 0.42)
                slots.append((p, pitch(across, depth)[0], sy, room))
        # One size for the whole eleven; only a name too long for it goes below.
        size = max(26, min(_fit(p.label or p.name, "cond", text, room) for p, _, _, room in slots))
        self._pitch_cache[key] = (slots, shirt, size)
        return self._pitch_cache[key]

    def _xi_pitch(self, size):
        """The whole pitch the elevens stand on, built once for both sides."""
        if "xi" not in self._pitch_cache:
            base, pitch = _pitch_base((0, 0, *size), 105.0)
            mask = Image.new("L", base.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, base.width - 1, base.height - 1],
                                                   radius=20, fill=255)
            self._pitch_cache["xi"] = (base, pitch, mask)
        return self._pitch_cache["xi"]

    # -- substitutions --
    def _subs(self, img: Image.Image, sc: Scene, lt: float) -> None:
        """One minute's changes, both sides on one card: who comes on over who
        goes off, beside his club's crest."""
        c: Change = sc.event
        self._scorebug(img, sc.score_before, lt)
        self._headline(img, "CAMBIO" if len(c.subs) == 1 else "CAMBIOS", ON_GREEN, lt, size=124,
                       pop_at=0.05)
        a = _out(_p(lt, 0.12, 0.35))
        _blit(img, _text_sprite(f"MINUTO {str(c.minute).replace('+', ' + ')}", "cond", 54, WHITE,
                                shadow=True), self.W / 2, self.Y(_NAME_Y), alpha=a)

        top, room = 0.292, self.Y(_GOAL_PANEL_BOTTOM) - self.Y(0.292)
        n = len(c.subs)
        row_h = min(184, (room - 36) // n)
        y0 = self.Y(top)
        x0, x1 = self.X(0.045), self.X(0.955)
        height = int(row_h * n + 36)
        q = _out(_p(lt, 0.05, 0.35))
        _blit(img, _panel_sprite(x1 - x0, height), (x0 + x1) / 2, y0 + height / 2 + (1 - q) * 60,
              alpha=q)
        crest = int(min(118, row_h * 0.70))
        big, small = int(min(68, row_h * 0.42)), int(min(50, row_h * 0.33))
        tx = x0 + 28 + crest + 30
        for k, s in enumerate(c.subs):
            q = _out(_p(lt, 0.25 + 0.12 * k, 0.3))
            if q <= 0:
                continue
            cy = y0 + 18 + row_h * (k + 0.5)
            slide = (1 - q) * 70
            team = side_of(self.m, s.team) or s.team
            url = self.m.away_logo if team == self.m.away else self.m.home_logo
            _blit(img, _crest_sprite(url, crest, team, self.acc(s.team)),
                  x0 + 28 + crest / 2, cy, alpha=q)
            if k:
                line = Image.new("RGBA", (x1 - x0 - 56, 2), (255, 255, 255, 34))
                _blit(img, line, (x0 + x1) / 2, cy - row_h / 2, alpha=q)
            for up, who, size, dy, col in ((True, s.on, big, -row_h * 0.20, WHITE),
                                           (False, s.off, small, row_h * 0.23, MUTED)):
                _blit(img, _arrow_sprite(up, int(size * 0.86)), tx + size * 0.43 + slide, cy + dy,
                      alpha=q)
                label = who + (" (lesión)" if s.injury and not up else "")
                fit = _fit(label, "cond", size, x1 - tx - size - 40)
                _blit(img, _text_sprite(label, "cond", fit, col), tx + size + 14 + slide,
                      cy + dy + 2, alpha=q, anchor="l")

    # -- a penalty that was not scored --
    def _miss(self, img: Image.Image, sc: Scene, lt: float) -> None:
        """Built like a goal and ending the other way: the run-up, the shot, and
        on the narrator's word the ball is stopped, or flies off. The score does
        not move and nothing flashes."""
        p: MissedPenalty = sc.event
        it = lt - (sc.impact - sc.start)
        color = self.acc(p.team)
        self._scorebug(img, sc.score_before, lt)
        play = goal_play.parse_miss(p.description)
        bar = play.where == "Al larguero"
        if it >= 0:
            text = {"saved": "¡PENALTI PARADO!",
                    "woodwork": "¡AL LARGUERO!" if bar else "¡AL PALO!"}.get(
                        p.outcome, "¡PENALTI FALLADO!")
            self._headline(img, text, RED, it, size=124)
        else:
            self._headline(img, _minute_label(p.minute), color, lt, size=140, pop_at=0.05)
        self._names(img, p.player, f"{p.team}  ·  {_minute_label(p.minute)}  ·  penalti", color, lt)

        x0, y0, x1, y1 = self._panel(img, lt, bottom=_GOAL_PANEL_BOTTOM)
        labels = [goal_play.BODY_ES.get(play.body or ""), play.where if it >= 0 else ""]
        chips = [lab for lab in labels if lab]
        foot = f"Parada de {p.keeper}" if p.keeper and it >= 0 else ""
        box = (x0 + 14, y0 + 14, x1 - 14, y1 - 26 - 52 - (44 if p.keeper else 0))
        size = (box[2] - box[0], box[3] - box[1])
        key = id(sc)
        if key not in self._pitch_cache:
            # Headroom over the bar, for the one that goes into the stand.
            base, pitch = _pitch_base((0, 64, *size), 24.0, [(0.0, 11.0)])
            mask = Image.new("L", base.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, base.width - 1, base.height - 1],
                                                   radius=20, fill=255)
            self._pitch_cache[key] = (base, pitch, mask)
        base, pitch, mask = self._pitch_cache[key]
        layer = base.copy()
        target = play.target or (0.0, 0.34)
        shot = _Shot(start=(0.0, 11.0), target=target, zone="penalty")
        legs = _legs(shot)
        starts, durs = _schedule(legs, sc.impact - sc.start, None)
        if play.target is None:
            # Not stated where it went: the ball waits on its spot, undrawn.
            it_ball = min(it, starts[0] - 0.01)
        else:
            it_ball = min(it, -0.001)           # never reaches "in the net"
        _draw_shot(layer, pitch, shot, color, lt, it_ball, legs, starts, durs, set())
        if it >= 0:
            bx, by, bz = legs[-1].at(1.0) if play.target else (0.0, 11.0, 0.0)
            cx, cy = pitch(bx, by, bz)
            mark = Image.new("RGBA", layer.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(mark)
            for k in range(2):
                q = _p(it, k * 0.12, 0.7)
                if 0 < q < 1:
                    r = 30 + 90 * q
                    d.ellipse([cx - r, cy - r, cx + r, cy + r],
                              outline=(*RED, int(230 * (1 - q))), width=5)
            q = _back(_p(it, 0.0, 0.25))
            r = 30 * max(q, 0.01)
            for sign in (-1, 1):
                for wide, col in ((20, INK), (12, RED)):
                    d.line([cx - r, cy - sign * r, cx + r, cy + sign * r], fill=(*col, 255),
                           width=wide)
            layer.alpha_composite(mark)
        view = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        view.paste(layer, (0, 0), mask)
        a = _out(_p(lt, 0.05, 0.35))
        _blit(img, view, (box[0] + box[2]) / 2, (box[1] + box[3]) / 2 + (1 - a) * 60, alpha=a)
        if chips:
            self._chips(img, [chips], box[3] + 36, lt, 0.45, color)
        if foot:
            _blit(img, _text_sprite(foot, "cond", _fit(foot, "cond", 34, self.W * 0.84), MUTED),
                  self.W / 2, y1 - 30, alpha=_out(_p(it, 0.2, 0.35)))

    # -- a shot off the woodwork --
    def _woodwork(self, img: Image.Image, sc: Scene, lt: float) -> None:
        """Drawn like a goal that ends on the frame of the goal: the shot from
        where it was struck and, on the narrator's word, the ball against the
        bar or the post — a ring, a shake, and a score that does not move."""
        w = sc.event
        it = lt - (sc.impact - sc.start)
        color = self.acc(w.team)
        self._scorebug(img, sc.score_before, lt)
        play = goal_play.parse_woodwork(w.description)
        if it >= 0:
            self._headline(img, "¡AL LARGUERO!" if play.part == "bar" else "¡AL PALO!", color,
                           it, size=124)
        else:
            self._headline(img, _minute_label(w.minute), color, lt, size=140, pop_at=0.05)
        self._names(img, w.player, f"{w.team}  ·  {_minute_label(w.minute)}", color, lt)

        x0, y0, x1, y1 = self._panel(img, lt, bottom=_GOAL_PANEL_BOTTOM)
        if play.origin not in _ZONES:
            # Where it was struck is not on record: the side's crest, ringing.
            self._crest_panel(img, w.team, color, lt, it, (x0, y0, x1, y1))
            return
        chips = [goal_play.BODY_ES.get(play.body or ""), goal_play.ORIGIN_ES.get(play.origin),
                 play.where if it >= 0 else "", goal_play.SITUATION_ES.get(play.situation)]
        rows = self._chip_layout([[c for c in chips[:2] if c], [c for c in chips[2:] if c]])
        assist = goal_play.assist_line(play)
        box = (x0 + 14, y0 + 14, x1 - 14, y1 - 26 - len(rows) * 52 - (44 if assist else 0))
        size = (box[2] - box[0], box[3] - box[1])
        shot = _Shot(start=_ZONES[play.origin][1], target=play.target, zone=play.origin,
                     head=play.body == "head")
        key = id(sc)
        if key not in self._pitch_cache:
            pts = _points(shot)
            base, pitch = _pitch_base((0, 64, *size), _span(pts, shot.zone, _HALF + 3.5), pts)
            mask = Image.new("L", base.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, base.width - 1, base.height - 1],
                                                   radius=20, fill=255)
            self._pitch_cache = {key: (base, pitch, mask)}
        base, pitch, mask = self._pitch_cache[key]
        layer = base.copy()
        legs = _legs(shot)
        starts, durs = _schedule(legs, sc.impact - sc.start, None)
        # The ball stops on the woodwork; it never goes in.
        _draw_shot(layer, pitch, shot, color, lt, min(it, -0.001), legs, starts, durs, set())
        if it >= 0:
            cx, cy = pitch(*legs[-1].at(1.0))
            mark = Image.new("RGBA", layer.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(mark)
            for k in range(3):
                q = _p(it, k * 0.1, 0.6)
                if 0 < q < 1:
                    r = 18 + 80 * q
                    d.ellipse([cx - r, cy - r, cx + r, cy + r],
                              outline=(*WHITE, int(235 * (1 - q))), width=6)
            layer.alpha_composite(mark)
        view = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        view.paste(layer, (0, 0), mask)
        a = _out(_p(lt, 0.05, 0.35))
        _blit(img, view, (box[0] + box[2]) / 2, (box[1] + box[3]) / 2 + (1 - a) * 60, alpha=a)
        self._chips(img, rows, box[3] + 36, lt, 0.45, color)
        if assist:
            a = _out(_p(lt, 0.75, 0.35))
            _blit(img, _text_sprite(assist, "cond", _fit(assist, "cond", 34, self.W * 0.84),
                                    MUTED), self.W / 2, y1 - 30, alpha=a)

    # -- goal --
    def _goal(self, img: Image.Image, sc: Scene, lt: float) -> None:
        g: Goal = sc.event
        it = lt - (sc.impact - sc.start)
        own = "own" in (g.kind or "").lower()
        side = self._goal_side(g)
        color = self.acc(side)

        flipped = it >= 0
        score = sc.score_after if flipped else sc.score_before
        pop = 1.0 + 0.5 * (1 - _back(_p(it, 0.0, 0.3))) if flipped else 1.0
        self._scorebug(img, score, lt, pop=pop)

        if flipped:
            self._headline(img, "¡AUTOGOL!" if own else "¡GOOOL!", color, it)
        else:
            self._headline(img, _minute_label(g.minute), color, lt, size=140, pop_at=0.05)
        if own:
            sub = (f"a favor de {side}  ·  {_minute_label(g.minute)}" if side
                   else f"en propia puerta  ·  {_minute_label(g.minute)}")
        else:
            pen = "  ·  penalti" if "pen" in (g.kind or "").lower() else ""
            sub = f"{g.team}  ·  {_minute_label(g.minute)}{pen}"
        self._names(img, g.player, sub, color, lt)

        x0, y0, x1, y1 = self._panel(img, lt, bottom=_GOAL_PANEL_BOTTOM)
        play = goal_play.parse(g.description, g.kind)
        geo = None if own else self.geometry.get(
            next((i for i, x in enumerate(self.m.goals) if x is g), -1))
        shot = None if own else _shot_spec(play, geo)
        if shot is not None:
            self._pitch_panel(img, sc, play, shot, color, lt, it, (x0, y0, x1, y1))
        else:
            self._crest_panel(img, side, color, lt, it, (x0, y0, x1, y1))

    def _pitch_panel(self, img, sc: Scene, play, shot: _Shot, color, lt, it, panel) -> None:
        x0, y0, x1, y1 = panel
        rows = self._chip_layout(goal_play.chip_rows(play, volley=shot.volley))
        assist = goal_play.assist_line(play)
        below = 26 + len(rows) * 52 + (44 if assist else 0)
        box = (x0 + 14, y0 + 14, x1 - 14, y1 - below)
        legs = _legs(shot)
        starts, durs = _schedule(legs, sc.impact - sc.start,
                                 None if sc.pass_at is None else sc.pass_at - sc.impact)
        attack, full, cut = self._views(sc, shot, legs, (box[2] - box[0], box[3] - box[1]))
        passes = [i for i, leg in enumerate(legs) if leg.kind == "pass"]
        balls = [i for i, leg in enumerate(legs) if leg.kind in ("pass", "attempt")]
        named, last = set(), []
        for i in reversed(balls):
            if legs[i].by not in named and len(last) < 4:
                named.add(legs[i].by)
                last.append(i)

        def render(view, labels, zoom, focus, zone):
            base, pitch, mask = view
            layer = base.copy()
            _draw_shot(layer, pitch, shot, color, lt, it, legs, starts, durs, labels, zone=zone)
            layer = _camera(layer, zoom, *focus(pitch))
            out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
            out.paste(layer, (0, 0), mask)
            return out

        def goal_mouth(pitch):
            return pitch(0, 0, pitch.goal_h / 2)

        # The camera: a slow push toward the goal through the move, a kick in
        # as the ball hits the net, and — for a move from the back — the whole
        # pitch first, cutting in to the attacking half as the ball crosses it.
        t_cut = starts[cut] + durs[cut] if cut is not None else -(sc.impact - sc.start)
        push = 0.05 * _out(_p(it, t_cut, -t_cut)) if t_cut < 0 else 0.05
        punch = 0.07 * math.sin(math.pi * _p(it, 0.0, 0.5)) if it >= 0 else 0.0
        near = render(attack, set(last), 1.0 + push + punch, goal_mouth, True)
        if full is not None and it < t_cut + 0.45:
            first = {balls[0]} | ({cut} if cut in balls else set())
            q = _p(it, t_cut - 0.05, 0.5)
            fpitch = full[1]
            focus = fpitch(0, attack[1].ymax / 2)
            far = render(full, first, 1.0 + 0.03 * _p(lt, 0.0, max(0.5, sc.impact - sc.start
                                                                   + t_cut)) + 1.2 * _out(q),
                         lambda _p_: focus, False)
            view = Image.blend(far, near, _out(q)) if q > 0 else far
        else:
            view = near
        a = _out(_p(lt, 0.05, 0.35))
        _blit(img, view, (box[0] + box[2]) / 2, (box[1] + box[3]) / 2 + (1 - a) * 60, alpha=a)

        if len(passes) >= 3:
            done = sum(1 for i in passes if it >= starts[i] + durs[i])
            if it >= starts[passes[0]]:
                n = max(done, 1)
                pill = _pill_sprite(f"{n} {'PASE' if n == 1 else 'PASES'}", "cond", 30, INK,
                                    (*GOLD, 255), pad_x=16, pad_y=6)
                _blit(img, pill, box[0] + 16, box[1] + 26, anchor="l", alpha=a)

        self._chips(img, rows, box[3] + 36, lt, 0.45, color)
        if assist:
            a = _out(_p(lt, 0.75, 0.35))
            size = _fit(assist, "cond", 34, self.W * 0.84)
            _blit(img, _text_sprite(assist, "cond", size, MUTED), self.W / 2, y1 - 30, alpha=a)

    def _views(self, sc: Scene, shot: _Shot, legs: list[_Leg], size):
        """The pitch views a goal is drawn on, built once per scene: the main
        view, the whole pitch for a move from the back (else None), and the leg
        on which that move crosses into the attacking half (else None)."""
        key = id(sc)
        if key in self._pitch_cache:
            return self._pitch_cache[key]
        pts = _points(shot)

        def view(ymax, fit, flag=None):
            base, pitch = _pitch_base((0, 0, *size), ymax, fit, flag=flag)
            mask = Image.new("L", base.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, base.width - 1, base.height - 1],
                                                   radius=20, fill=255)
            return base, pitch, mask

        cut = None if shot.start[1] > _DEEP else _shots_cut(legs)
        if shot.start[1] > _DEEP:
            ymax = min(_FULL, max(y for _, y in pts) + 6.0)
            attack, full = view(ymax, pts), None
        elif cut is not None:
            rest = [shot.start] + [legs[i].at(1.0)[:2] for i in range(cut, len(legs))]
            ymax = _span(rest, shot.zone, _HALF + 3.5)
            attack = view(ymax, [pt for pt in pts if pt[1] <= ymax], _corner_flag(shot))
            full = view(min(_FULL, max(y for _, y in pts) + 6.0), pts)
        else:
            ymax = _span(pts, shot.zone, _HALF + 3.5)
            attack, full = view(ymax, [pt for pt in pts if pt[1] <= ymax], _corner_flag(shot)), None
        self._pitch_cache = {key: (attack, full, cut)}
        return attack, full, cut

    def _crest_panel(self, img, side: str, color, lt, it, panel) -> None:
        """No play on record (an own goal, or a feed without descriptions): the
        scoring side's crest, with the ripple at the moment of the goal."""
        x0, y0, x1, y1 = panel
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        url = self.m.home_logo if side == self.m.home else self.m.away_logo
        size = int((y1 - y0) * 0.55)
        a = _out(_p(lt, 0.1, 0.4))
        _blit(img, _crest_sprite(url, size, side, color), cx, cy, alpha=a,
              scale=0.85 + 0.15 * a + (0.1 * (1 - _out(_p(it, 0, 0.4))) if it >= 0 else 0))
        if it >= 0:
            layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(layer)
            for k in range(3):
                q = _p(it, k * 0.14, 0.9)
                if 0 < q < 1:
                    r = size * (0.55 + 0.6 * q)
                    d.ellipse([cx - r, cy - r, cx + r, cy + r],
                              outline=(*color, int(230 * (1 - q))), width=5)
            img.alpha_composite(layer)

    # -- card --
    def _card(self, img: Image.Image, sc: Scene, lt: float) -> None:
        c: Card = sc.event
        color = self.acc(c.team)
        self._scorebug(img, sc.score_before, lt)
        red = c.color == "Red"
        double = red and (getattr(c, "second_yellow", False) or any(
            o.player == c.player and o.color == "Yellow"
            and minute_num(o.minute) <= minute_num(c.minute) for o in self.m.cards))
        # A sending-off is built like a goal: the minute until the narrator
        # says "roja", then the card slams in with a red hit (flash, shake,
        # shockwave, burning edges) — the moment the scene exists for.
        it = lt - (sc.impact - sc.start) if red and sc.impact is not None else None
        if it is not None and it < 0:
            self._headline(img, _minute_label(c.minute), RED, lt, size=140, pop_at=0.05)
        elif red:
            self._headline(img, "¡EXPULSADO!", RED, it if it is not None else lt, size=130,
                           pop_at=0.0 if it is not None else 0.05)
        else:
            self._headline(img, "AMARILLA", (196, 150, 0), lt, size=130, pop_at=0.05)
        self._names(img, c.player, f"{c.team}  ·  {_minute_label(c.minute)}", color, lt)

        x0, y0, x1, y1 = self._panel(img, lt, bottom=0.535)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 - 20
        ch = int((y1 - y0) * 0.62)
        cw = int(ch * 0.7)
        cards = [YELLOW, RED] if double else [RED if red else YELLOW]
        if it is not None:
            # Dropped from above the panel, landing exactly on the word.
            land = _p(it, -0.18, 0.18)
            scale, alpha = 1.0 + 0.8 * (1 - land) ** 2, min(1.0, land * 3)
            flip = 1.0 if land > 0 else 0.0
        else:
            flip, scale, alpha = _back(_p(lt, 0.1, 0.4)), 1.0, 1.0
        for k, col in enumerate(cards):
            spr = _card_sprite(col, cw, ch).rotate(-8 + 16 * k, expand=True,
                                                   resample=Image.BICUBIC)
            if flip > 0.02:
                spr = spr.resize((max(1, int(spr.width * flip)), spr.height), Image.BILINEAR)
                off = (k - (len(cards) - 1) / 2) * cw * 0.55
                _blit(img, spr, cx + off * scale, cy, alpha=alpha, scale=scale)
        if it is not None and it >= 0:
            layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(layer)
            for k in range(3):
                q = _p(it, k * 0.12, 0.85)
                if 0 < q < 1:
                    r = ch * (0.5 + 0.9 * q)
                    d.ellipse([cx - r, cy - r * 0.8, cx + r, cy + r * 0.8],
                              outline=(*RED, int(235 * (1 - q))), width=6)
            img.alpha_composite(layer)
        reason = self._reason(c, double)
        if reason:
            start = (sc.impact - sc.start + 0.25) if it is not None else 0.4
            self._chips(img, [[reason]], y1 - 58, lt, start, RED if red else (196, 150, 0))

    @staticmethod
    def _reason(c: Card, double: bool) -> str:
        if double:
            return "Doble amarilla"
        low = (c.reason or "").lower()
        for en, es in _REASON_ES.items():
            if low.startswith(en):
                rest = c.reason[len(en):].strip()
                return f"{es} sobre {rest[3:]}" if rest.lower().startswith("on ") else es
        return ""

    # -- final whistle --
    # -- the penalty shoot-out --
    def _kicks(self) -> list:
        """The kicks in the order they are shown: the sides' first kicks, then
        their second ones, and so on, home first."""
        by_side = [sorted((k for k in self.m.shootout if k.team == team), key=lambda k: k.number)
                   for team in (self.m.home, self.m.away)]
        return [k for row in zip_longest(*by_side) for k in row if k is not None]

    def _kick_times(self, sc: Scene) -> list[float]:
        """When each kick appears, in seconds of the scene: spread over most of
        it, so the list fills while the voice tells the shoot-out."""
        kicks = self._kicks()
        if not kicks:
            return [0.0]
        span = max(0.6, min(1.1, ((sc.end - sc.start) * 0.85 - 0.9) / len(kicks)))
        return [0.9 + span * i for i in range(len(kicks))]

    def _shootout(self, img: Image.Image, sc: Scene, lt: float) -> None:
        """Every kick of the shoot-out, each side in its column under its crest:
        a tick for a goal, a cross for a miss, appearing one by one beneath the
        shoot-out score."""
        m, W = self.m, self.W
        q = _back(_p(lt, 0.0, 0.35))
        _blit(img, _pill_sprite("TANDA DE PENALTIS", "head", 58, INK, (*GOLD, 255), pad_x=30,
                                pad_y=10), W / 2, self.Y(0.135), alpha=min(1.0, q * 1.5), scale=q)
        cy, size = self.Y(0.23), int(W * 0.17)
        a = _out(_p(lt, 0.1, 0.4))
        for team, url, accent, fx in ((m.home, m.home_logo, self.home_acc, 0.2),
                                      (m.away, m.away_logo, self.away_acc, 0.8)):
            _blit(img, _crest_sprite(url, size, team, accent), self.X(fx), cy, alpha=a)
        dash = Image.new("RGBA", (34, 12), (0, 0, 0, 0))
        ImageDraw.Draw(dash).rounded_rectangle([0, 0, 33, 11], radius=5, fill=WHITE)
        _scoreline(img, m.home_pens or 0, m.away_pens or 0, W / 2, cy, size=150,
                   offset=W * 0.075, room=W * 0.56 - size, dash=dash, alpha=a, stroke=6,
                   stroke_fill=INK, shadow=True)

        x0, y0, x1, y1 = self._panel(img, lt, top=0.305)
        kicks, times = self._kicks(), self._kick_times(sc)
        per_side = max(1, max(sum(k.team == t for k in kicks) for t in (m.home, m.away)))
        row = min(86.0, (y1 - y0 - 40) / per_side)
        col_w = (x1 - x0) / 2
        seen = {m.home: 0, m.away: 0}
        for k, at in zip(kicks, times, strict=True):
            n = seen[k.team]
            seen[k.team] += 1
            if lt < at:
                continue
            p = _out(_p(lt, at, 0.3))
            left = x0 + (0 if k.team == m.home else col_w) + 34
            y = y0 + 20 + row * n + row / 2
            r = min(26, row * 0.32)
            icon = Image.new("RGBA", (int(2 * r + 8), int(2 * r + 8)), (0, 0, 0, 0))
            d = ImageDraw.Draw(icon)
            c = r + 4
            d.ellipse([4, 4, 4 + 2 * r, 4 + 2 * r], fill=(*(ON_GREEN if k.scored else RED), 255))
            if k.scored:
                d.line([(c - r * 0.45, c + r * 0.02), (c - r * 0.1, c + r * 0.38),
                        (c + r * 0.48, c - r * 0.36)], fill=WHITE, width=max(3, int(r * 0.22)))
            else:
                for sgn in (-1, 1):
                    d.line([(c - r * 0.38, c - sgn * r * 0.38), (c + r * 0.38, c + sgn * r * 0.38)],
                           fill=WHITE, width=max(3, int(r * 0.22)))
            _blit(img, icon, left + r, y, alpha=p, scale=0.6 + 0.4 * _back(_p(lt, at, 0.3)))
            name, fsize = _fit_name(k.player, "cond", min(44, int(row * 0.5)),
                                    col_w - 2 * r - 70)
            _blit(img, _text_sprite(name.upper(), "cond", fsize, WHITE if k.scored else MUTED),
                  left + 2 * r + 18 + (1 - p) * 30, y, alpha=p, anchor="l")

    def _final(self, img: Image.Image, sc: Scene, lt: float) -> None:
        m, W = self.m, self.W
        label = "FINAL"
        if m.home_pens is not None or m.status == "PEN":
            label = "FINAL  ·  PENALTIS"
        elif m.status == "AET":
            label = "FINAL  ·  PRÓRROGA"
        a = _back(_p(lt, 0.0, 0.35))
        _blit(img, _pill_sprite(label, "cond", 46, INK, (*WHITE, 255), pad_x=30, pad_y=10),
              W / 2, self.Y(0.128), alpha=min(1.0, a * 1.5), scale=a)

        cy = self.Y(0.198)
        size = int(W * 0.16)
        for team, url, accent, fx in ((m.home, m.home_logo, self.home_acc, 0.17),
                                      (m.away, m.away_logo, self.away_acc, 0.83)):
            q = _out(_p(lt, 0.08, 0.35))
            _blit(img, _crest_sprite(url, size, team, accent), self.X(fx), cy, alpha=q)
        q = _p(lt, 0.15, 0.3)
        hcol, acol = WHITE, WHITE
        if (m.home_goals or 0) != (m.away_goals or 0):
            hcol, acol = ((GOLD, WHITE) if (m.home_goals or 0) > (m.away_goals or 0)
                          else (WHITE, GOLD))
        dash = Image.new("RGBA", (34, 12), (0, 0, 0, 0))
        ImageDraw.Draw(dash).rounded_rectangle([0, 0, 33, 11], radius=5, fill=WHITE)
        _scoreline(img, m.home_goals or 0, m.away_goals or 0, W / 2, cy, size=150,
                   offset=W * 0.11, room=W * 0.59 - size, dash=dash, fills=(hcol, acol),
                   alpha=min(1.0, q * 2), scale=1.0 + 0.4 * (1 - _out(q)),
                   stroke=5, stroke_fill=INK, shadow=True)
        if m.home_pens is not None and m.away_pens is not None:
            _blit(img, _text_sprite(f"PENALTIS  {m.home_pens}-{m.away_pens}", "cond", 40, GOLD),
                  W / 2, cy + 98, alpha=q)

        # Every scorer (and sending-off) under each side, like a TV final card: a
        # line per player with all his minutes, and nobody folded into a "+5
        # más" — the 10-0 of Rōnin FC hid half its goals behind one.
        cols = {m.home: [], m.away: []}
        for side, icon, text in self._final_lines():
            if side in cols:
                cols[side].append((icon, text))
        stats = self._stat_rows()
        top = self.Y(0.262)
        rows = max(len(items) for items in cols.values())
        # The MVP closes the card, under the statistics: they, and the list
        # above them, make room for him.
        bottom = self.Y(_PANEL_BOTTOM) - (self.Y(_MVP_H + 0.024) if self.mvp else 0)
        # The statistics keep their place under the list, so a long list gets
        # tighter lines instead of pushing them off the card; with none (the
        # Catalan tiers) the list has the card to itself and reads larger.
        room = bottom - top - (40 + 58 * len(stats) if stats else 0)
        line_h = max(24, min(46 if stats else 62, room / max(rows, 1)))
        text_size = int(34 * line_h / 46)
        alone = min(len(items) for items in cols.values()) == 0
        for side, fx, anchor in ((m.home, 0.06, "l"), (m.away, 0.94, "r")):
            for k, (icon, text) in enumerate(cols[side]):
                q = _out(_p(lt, 0.35 + 0.07 * k, 0.3))
                fit = _fit(text, "cond", text_size, W * (0.80 if alone else 0.39), floor=20)
                spr = _pill_sprite(text, "cond", fit, WHITE, (0, 0, 0, 0), pad_x=0, pad_y=2,
                                   icon=icon)
                _blit(img, spr, self.X(fx), top + k * line_h, alpha=q, anchor=anchor)

        if stats:
            p_top = top + max(rows, 1) * line_h + 10
            row_h = min(86, (bottom - p_top - 30) / len(stats))
            p_bot = p_top + 30 + row_h * len(stats)
            if row_h >= 58:
                x0, x1 = self.X(0.045), self.X(0.955)
                a = _out(_p(lt, 0.5, 0.35))
                _blit(img, _panel_sprite(x1 - x0, int(p_bot - p_top)), (x0 + x1) / 2,
                      (p_top + p_bot) / 2, alpha=a)
                for k, (label, hv, av, hs, as_) in enumerate(stats):
                    self._stat_row(img, label, hv, av, hs, as_,
                                   p_top + 18 + k * row_h, row_h, lt, 0.7 + 0.15 * k)
        if self.mvp is not None:
            q = _back(_p(lt, self._mvp_in(sc), 0.45))
            band = self._mvp_sprite()
            _blit(img, band, W / 2, self.Y(_PANEL_BOTTOM) - band.height / 2,
                  alpha=min(1.0, q * 1.6), scale=0.86 + 0.14 * q)

    def _mvp_in(self, sc: Scene) -> float:
        """When the MVP comes onto the final card: as the voice names him, or
        once the statistics are in when he is shown without being read out."""
        return sc.mvp_at - sc.start if sc.mvp_at is not None else 1.8

    def _mvp_sprite(self) -> Image.Image:
        """The MVP's band: his crest, his name and why, his shirt, and a gold
        "NUESTRO MVP" tag on its top edge."""
        if self._mvp_band is not None:
            return self._mvp_band
        mvp, W = self.mvp, self.W
        w, h, tag_h = int(W * 0.91), self.Y(_MVP_H), 30
        band = Image.new("RGBA", (w, h + tag_h), (0, 0, 0, 0))
        ImageDraw.Draw(band).rounded_rectangle([2, tag_h, w - 3, tag_h + h - 3], radius=28,
                                               fill=(10, 14, 28, 232), outline=(*GOLD, 255),
                                               width=4)
        tag = _pill_sprite("NUESTRO MVP", "cond", 36, INK, (*GOLD, 255), pad_x=24,
                           pad_y=8, icon="star")
        band.alpha_composite(tag, ((w - tag.width) // 2, tag_h - tag.height // 2 + 2))
        mid = tag_h + h / 2 + 8
        accent = self.acc(mvp.team)
        crest = int(h * 0.62)
        url = self.m.home_logo if mvp.team == self.m.home else self.m.away_logo
        _blit(band, _crest_sprite(url, crest, mvp.team, accent), 34 + crest / 2, mid)
        player = self._player(mvp.player)
        shirt = int(h * 0.62)
        if player is not None and player.number:
            kit = KEEPER if mvp.saves else accent
            _blit(band, _shirt_sprite(player.number, kit, shirt), w - 30 - shirt / 2, mid)
        x0 = 34 + crest + 26
        room = w - x0 - (shirt + 50 if player is not None and player.number else 34)
        name, size = _fit_name(mvp.player.upper(), "cond", 64, room, floor=34)
        _blit(band, _text_sprite(name, "cond", size, WHITE), x0, mid - 22, anchor="l")
        why = "  ·  ".join(why_shown(mvp))
        _blit(band, _text_sprite(why, "cond", _fit(why, "cond", 38, room), GOLD), x0, mid + 30,
              anchor="l")
        self._mvp_band = band
        return band

    def _player(self, name: str):
        """The player of that name in either squad (for his shirt number)."""
        for xi in (self.m.home_lineup, self.m.away_lineup):
            for p in [*xi.players, *xi.bench] if xi else []:
                if p.name == name:
                    return p
        return None

    def _final_lines(self) -> list[tuple[str | None, str, str]]:
        """(side, icon, text) for the final card, in the order of each player's
        first goal: "G. Nolla 12', 24', 39'". An own goal is a line of its own,
        under the side it counts for, apart from any he scored at the right end."""
        m = self.m
        by: dict[tuple, list[str]] = {}
        for g in sorted(m.goals, key=lambda g: minute_num(g.minute)):
            own = "own" in (g.kind or "").lower()
            tag = " p.p." if own else " pen." if "pen" in (g.kind or "").lower() else ""
            by.setdefault((self._goal_side(g), g.player, own), []).append(
                f"{_minute_label(g.minute)}{tag}")
        lines = [(side, "ball", f"{_short_name(player)} {', '.join(minutes)}")
                 for (side, player, _own), minutes in by.items()]
        return lines + [(side_of(m, c.team), "red",
                         f"{_short_name(c.player)} {_minute_label(c.minute)}")
                        for c in m.cards if c.color == "Red"]

    def _stat_rows(self):
        st = self.m.stats or {}
        hs, as_ = st.get(self.m.home), st.get(self.m.away)
        if not hs or not as_:
            return []
        rows = []
        for key, label, pct in (("possession", "POSESIÓN", True), ("shots", "TIROS", False),
                                ("shots_on", "A PUERTA", False), ("corners", "CÓRNERS", False)):
            h, a = hs.get(key), as_.get(key)
            if h is None or a is None:
                continue
            try:
                h, a = float(h), float(a)
            except (TypeError, ValueError):
                continue
            hv = f"{round(h)}%" if pct else str(int(h))
            av = f"{round(a)}%" if pct else str(int(a))
            total = (h + a) or 1.0
            rows.append((label, hv, av, h / total, a / total))
        return rows

    def _stat_row(self, img, label, hv, av, hshare, ashare, y, row_h, lt, start) -> None:
        W = self.W
        a = _out(_p(lt, start, 0.3))
        g = _out(_p(lt, start + 0.1, 0.8))
        mid = y + row_h * 0.34
        _blit(img, _text_sprite(label, "cond", 32, MUTED), W / 2, mid, alpha=a)
        _blit(img, _text_sprite(hv, "cond", 46, WHITE), self.X(0.09), mid, alpha=a, anchor="l")
        _blit(img, _text_sprite(av, "cond", 46, WHITE), self.X(0.91), mid, alpha=a, anchor="r")
        bar_y = y + row_h * 0.72
        half = W * 0.41
        layer = Image.new("RGBA", (W, int(row_h) + 4), (0, 0, 0, 0))
        top = int(y)
        bar_y -= top
        d = ImageDraw.Draw(layer)
        d.rounded_rectangle([W / 2 - half, bar_y - 5, W / 2 + half, bar_y + 5], radius=5,
                            fill=(255, 255, 255, int(40 * a)))
        # A side on zero (no corners, no shot on target) gets no bar at all; a
        # bar shorter than its own rounded ends would also be an invalid box.
        if half * hshare * g >= 13:
            d.rounded_rectangle([W / 2 - half * hshare * g, bar_y - 5, W / 2 - 3, bar_y + 5],
                                radius=5, fill=(*self.home_acc, 255))
        if half * ashare * g >= 13:
            d.rounded_rectangle([W / 2 + 3, bar_y - 5, W / 2 + half * ashare * g, bar_y + 5],
                                radius=5, fill=(*self.away_acc, 255))
        img.alpha_composite(layer, (0, top))

    # -- outro --
    def _outro(self, img: Image.Image, lt: float) -> None:
        m, W = self.m, self.W
        y = self.Y(0.118)
        if self.table:
            y = self._table(img, lt, y)
        else:
            cy = self.Y(0.19)
            size = int(W * 0.17)
            for team, url, accent, fx in ((m.home, m.home_logo, self.home_acc, 0.2),
                                          (m.away, m.away_logo, self.away_acc, 0.8)):
                q = _out(_p(lt, 0.0, 0.35))
                _blit(img, _crest_sprite(url, size, team, accent), self.X(fx), cy, alpha=q)
            q = _out(_p(lt, 0.1, 0.35))
            dash = Image.new("RGBA", (34, 12), (0, 0, 0, 0))
            ImageDraw.Draw(dash).rounded_rectangle([0, 0, 33, 11], radius=5, fill=WHITE)
            style = dict(stroke=5, stroke_fill=INK, shadow=True)
            pair = _text_sprite("0   0", "head", 140, WHITE, **style).width
            zero = _text_sprite("0", "head", 140, WHITE, **style).width
            _scoreline(img, m.home_goals or 0, m.away_goals or 0, W / 2, cy, size=140,
                       offset=(pair - zero) / 2, room=W * 0.53 - size, dash=dash, alpha=q,
                       **style)
            y = self.Y(0.30)

        from .narrator import _comment_question
        question = _comment_question(m).strip()
        f = _font("cond", 60)
        lines = _wrap(question.upper(), f, W * 0.78, max_lines=3)
        bh = 40 + 64 * len(lines) + 50
        top = y + 26
        q = _back(_p(lt, 0.35, 0.4))
        bubble = Image.new("RGBA", (int(W * 0.88), bh + 30), (0, 0, 0, 0))
        d = ImageDraw.Draw(bubble)
        d.rounded_rectangle([0, 0, bubble.width - 1, bh], radius=34, fill=(10, 14, 28, 225),
                            outline=(*GOLD, 255), width=4)
        d.polygon([(bubble.width * 0.18, bh - 2), (bubble.width * 0.25, bh - 2),
                   (bubble.width * 0.16, bh + 28)], fill=(*GOLD, 255))
        for k, line in enumerate(lines):
            spr = _text_sprite(line, "cond", 60, WHITE)
            _blit(bubble, spr, bubble.width / 2, 40 + 32 + 64 * k)
        tip = _text_sprite("DÉJALO EN LOS COMENTARIOS", "cond", 34, GOLD)
        _blit(bubble, tip, bubble.width / 2, bh - 34)
        _blit(img, bubble, W / 2, top + bubble.height / 2, alpha=min(1.0, q * 1.5),
              scale=0.85 + 0.15 * q)
        self._follow_y = int(top + bubble.height + 70)

    def _table(self, img: Image.Image, lt: float, top: int) -> int:
        """Rows of the table around both teams, both highlighted. Returns the
        y where the table ends."""
        rows = self.table
        names = [r["team"] for r in rows]
        hi = [names.index(t) for t in (self.m.home, self.m.away) if t in names]
        if len(hi) < 2:
            return top
        lo_i, hi_i = min(hi), max(hi)
        if hi_i - lo_i <= 4:
            start = max(0, min(lo_i - 1, hi_i - 4))
            picked = rows[start:start + 6]
            gaps = set()
        else:
            a_rows = rows[max(0, lo_i - 1):lo_i + 2]
            b_rows = rows[max(0, hi_i - 1):hi_i + 2]
            picked = a_rows + b_rows
            gaps = {len(a_rows)}
        W = self.W
        x0, x1 = self.X(0.045), self.X(0.955)
        row_h = 62
        head_h = 70
        height = head_h + row_h * len(picked) + (24 if gaps else 0) + 20
        a = _out(_p(lt, 0.0, 0.35))
        _blit(img, _panel_sprite(x1 - x0, height), W / 2, top + height / 2, alpha=a)
        comp = competitions.name_es(self.m.competition).upper()
        title = f"CLASIFICACIÓN{'  ·  ' + comp if comp else ''}"
        _blit(img, _text_sprite(title, "cond", 40, GOLD), x0 + 30, top + 40, alpha=a, anchor="l")
        for lab, fx in (("PJ", 0.70), ("DG", 0.80), ("PTS", 0.90)):
            _blit(img, _text_sprite(lab, "cond", 30, MUTED), self.X(fx), top + 42, alpha=a)
        y = top + head_h
        hl = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(hl)
        for k, r in enumerate(picked):
            if k in gaps:
                y += 24
            q = _out(_p(lt, 0.1 + 0.06 * k, 0.3))
            if r["team"] in (self.m.home, self.m.away) and q > 0:
                accent = self.acc(r["team"])
                d.rounded_rectangle([x0 + 12, y + 4, x1 - 12, y + row_h - 4], radius=14,
                                    fill=(*_mix(accent, INK, 0.7), int(235 * q)),
                                    outline=(*accent, int(255 * q)), width=3)
            y += row_h
        img.alpha_composite(hl)
        y = top + head_h
        for k, r in enumerate(picked):
            if k in gaps:
                _blit(img, _text_sprite("···", "cond", 36, MUTED), W / 2, y + 10, alpha=a)
                y += 24
            q = _out(_p(lt, 0.1 + 0.06 * k, 0.3))
            cy = y + row_h / 2
            mine = r["team"] in (self.m.home, self.m.away)
            col = WHITE if mine else (205, 212, 228)
            _blit(img, _text_sprite(str(r["rank"]), "cond", 40, col), x0 + 58, cy + 2, alpha=q)
            _blit(img, _crest_sprite(r.get("flag", ""), 44, r["team"], self.acc(r["team"])),
                  x0 + 118, cy, alpha=q)
            name = r["team"]
            size = _fit(name, "cond", 40, W * 0.40)
            _blit(img, _text_sprite(name, "cond", size, col), x0 + 154, cy + 2, alpha=q, anchor="l")
            gd = f"{r['gd']:+d}" if r["gd"] else "0"
            for val, fx, f_size in ((str(r["played"]), 0.70, 36), (gd, 0.80, 36),
                                    (str(r["points"]), 0.90, 42)):
                _blit(img, _text_sprite(val, "cond", f_size, col), self.X(fx), cy + 2, alpha=q)
            y += row_h
        return top + height
