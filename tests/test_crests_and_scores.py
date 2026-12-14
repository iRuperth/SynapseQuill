"""Crests fill their space, and a score never runs into its dash.

Both came out of Rōnin FC 10-0 San Lorenzo. The rival's crest arrived as a
60-pixel thumbnail and was only ever shrunk to fit, never enlarged, so it sat in
its box at a fraction of Rōnin's size. And every scoreline was two numbers
centred at fixed points either side of the dash — right for one digit a side,
and wrong for ten: the "10" landed on top of the dash.
"""

from PIL import Image

from pipeline import match_scenes as ms
from pipeline.data_sources.ronin_digital import _crest


def _crest_of(monkeypatch, raw):
    ms._crest_sprite.cache_clear()
    monkeypatch.setattr(ms, "_crest_raw", lambda url: raw)
    return ms._crest_sprite("crest", 300, "San Lorenzo", (200, 30, 40))


def _drawn(img):
    """Width and height of what is actually painted."""
    x0, y0, x1, y1 = img.getchannel("A").getbbox()
    return x1 - x0, y1 - y0


def test_a_thumbnail_crest_is_enlarged_to_fill_its_box(monkeypatch):
    raw = Image.new("RGBA", (60, 60), (0, 0, 0, 0))
    raw.paste((200, 30, 40, 255), (4, 0, 55, 60))          # San Lorenzo's 60 px shield
    assert max(_drawn(_crest_of(monkeypatch, raw))) == 300


def test_transparent_margins_do_not_make_a_crest_look_smaller(monkeypatch):
    raw = Image.new("RGBA", (500, 500), (0, 0, 0, 0))
    raw.paste((20, 20, 20, 255), (61, 61, 438, 438))       # Rōnin's logo: 12 % margins
    assert _drawn(_crest_of(monkeypatch, raw)) == (300, 300)


def test_the_cdn_is_asked_for_a_crest_worth_drawing():
    assert _crest("https://cdn.resfu.com/img_data/equipos/3829.png?size=60x&lossy=1") == \
        "https://cdn.resfu.com/img_data/equipos/3829.png?size=500x&lossy=1"
    assert _crest("https://roninfc.digital/ronin-logo.png") == "https://roninfc.digital/ronin-logo.png"


def _layout(monkeypatch, home, away, **kw):
    """Where _scoreline puts each piece: [(kind, left, right)] in pixels."""
    placed = []

    def blit(base, sprite, cx, cy, *, alpha=1.0, scale=1.0, anchor="c"):
        w = sprite.width * scale
        left = cx - w / 2 if anchor == "c" else cx if anchor == "l" else cx - w
        placed.append((left, left + w))
    monkeypatch.setattr(ms, "_blit", blit)
    dash = Image.new("RGBA", (54, 18), (255, 255, 255, 255))
    style = dict(stroke=8, stroke_fill=ms.INK, shadow=True)
    ms._scoreline(Image.new("RGBA", (1080, 400)), home, away, 540, 200, size=230,
                  offset=1080 * 0.09, room=1080 * 0.25, dash=dash, **style)
    pad = ms._sprite_pad(8, True)
    (hl, hr), (al, ar), (dl, dr) = placed
    return dict(home=(hl + pad, hr - pad), away=(al + pad, ar - pad), dash=(dl, dr))


def test_a_ten_stays_clear_of_the_dash(monkeypatch):
    got = _layout(monkeypatch, 10, 0)
    assert got["dash"][0] - got["home"][1] >= 10            # glyph edge to dash: real air
    assert got["away"][0] - got["dash"][1] >= 10


def test_a_ten_fits_between_the_crests(monkeypatch):
    got = _layout(monkeypatch, 10, 0)
    assert got["away"][1] - got["home"][0] <= 1080 * 0.25


def test_one_digit_a_side_keeps_its_symmetry(monkeypatch):
    got = _layout(monkeypatch, 2, 1)
    centre = (got["dash"][0] + got["dash"][1]) / 2
    assert centre == 540
    assert abs((centre - got["home"][1]) - (got["away"][0] - centre)) <= 2
