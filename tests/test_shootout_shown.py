"""A match settled on penalties says so from the first frame.

Antequera CF 1-1 Villarreal, won 4-2 on penalties, opened on "¡A PENALTIS!"
over a 1-1, with "Antequera CF 1-1 Villarreal" as its title: it read as a draw
until the final card.
"""

from pipeline import narrator
from pipeline.match_monitor import Goal, Match
from pipeline.match_scenes import ReelRenderer
from pipeline.narrator import _finalise_title
from pipeline.scene_timeline import build


def _match(**kw):
    return Match(1, "PEN", "Antequera CF", "Villarreal", 1, 1, **{**dict(
        home_pens=4, away_pens=2, round="round-of-32",
        goals=[Goal("Gerard Moreno", "Villarreal", "20", "Normal Goal"),
               Goal("Adrià Gené", "Antequera CF", "61", "Normal Goal")]), **kw})


def _renderer(m):
    return ReelRenderer(m, build(m, [{"start": 0.0, "end": 2.0, "text": "¡Copa!"}], 20.0),
                        1080, 1920, 20.0)


def test_the_cover_says_who_went_through_and_the_shootout():
    r = _renderer(_match())
    assert r._hook_tag()[0] == "¡PASA EL ANTEQUERA CF!"
    assert r._after_score() == "PENALTIS  4-2"
    away = _renderer(_match(home_pens=3, away_pens=5))
    assert away._hook_tag()[0] == "¡PASA EL VILLARREAL!"
    final = _renderer(_match(round="final"))
    assert final._hook_tag()[0] == "¡EL ANTEQUERA CF, CAMPEÓN!"


def test_extra_time_is_said_too_and_a_plain_result_adds_nothing():
    aet = Match(2, "AET", "Antequera CF", "Villarreal", 2, 1, round="round-of-32")
    assert _renderer(aet)._after_score() == "TRAS LA PRÓRROGA"
    plain = Match(3, "FT", "Antequera CF", "Villarreal", 2, 1)
    assert _renderer(plain)._after_score() == ""


def test_the_cover_renders():
    assert _renderer(_match()).thumbnail().size == (1080, 1920)


def test_the_title_carries_the_shootout_in_its_own_order():
    m = _match()
    assert _finalise_title("Tensión en la Copa, Antequera CF 1-1 Villarreal", m).endswith(
        "Antequera CF 1-1 Villarreal (4-2 en penaltis)")
    assert _finalise_title("Batacazo, Villarreal 1-1 Antequera CF", m).endswith("(2-4 en penaltis)")
    told = "El Antequera elimina al Villarreal en los penaltis, Antequera CF 1-1 Villarreal"
    assert _finalise_title(told, m) == told


def test_the_shootout_is_said_first(monkeypatch):
    """In Spanish the reel's own opening line says it; in another language the
    narrator's first sentence does."""
    from pipeline.opening_speech import opening_line
    assert opening_line(_match()).endswith(", que ganó el Antequera CF en los penaltis.")
    asked = {}
    monkeypatch.setattr(narrator, "call_llm",
                        lambda messages, **k: asked.setdefault("m", messages) and "ok")
    narrator.narrate(_match(), language="en")
    assert "settled on penalties, and who went through" in asked["m"][0]["content"]


def test_the_final_card_comes_up_with_the_shootout():
    """FC Cartagena 1-1 Sevilla kept its last booking on screen through every kick."""
    from pipeline.match_monitor import Card
    m = _match(cards=[Card("Daniel Perejón", "Antequera CF", "120", "Yellow")])
    told = ["Al 20, Gerard Moreno marca, ¡GOOOL!", "Al 61, Adrià Gené empata, ¡GOOOL!",
            "Al 120, amarilla para Daniel Perejón.",
            "En la tanda de penaltis, Pape Gueye falla y Alberto Moleiro también.",
            "Y termina 1 a 1; el Antequera pasa 4-2 en los penaltis.",
            "¿Quién merecía avanzar? ¡Comenten y síguenos!"]
    cues, t = [], 0.0
    for sentence in told:
        d = len(sentence.split()) / 3.0
        cues.append({"start": t, "end": t + d, "text": sentence})
        t += d + 0.2
    final = next(s for s in build(m, cues, t) if s.kind == "final")
    # During the kicks, not at "Y termina" after them.
    assert cues[3]["start"] - 0.5 <= final.start < cues[3]["end"]
