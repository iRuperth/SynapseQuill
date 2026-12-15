"""What the new scenes put on screen, and what the final card no longer hides.

Rōnin FC 10-0 San Lorenzo closed on five goals and "+5 más": the card that sums
the match up left out half of it.
"""

import pytest

from pipeline import match_scenes as ms
from pipeline.lineups import rows_by_number
from pipeline.match_monitor import Card, Goal, Lineup, Match, MissedPenalty, Player, Sub
from pipeline.scene_timeline import build

SCORERS = [("G. Nolla", "12"), ("G. Nolla", "24"), ("M. Pelaz", "27"), ("Josimar Quintero", "30"),
           ("R. Carbó", "36"), ("G. Nolla", "39"), ("S. Louah", "52"), ("S. Louah", "68"),
           ("S. Louah", "71"), ("N. Louah", "74")]


def _xi(team):
    return Lineup(team, rows_by_number([Player(f"Jugador {n}", f"Jugador {n}", str(n))
                                        for n in range(1, 12)]))


def _match(**kw):
    return Match(1, "FT", "Rōnin FC", "San Lorenzo", 10, 0, competition="Tercera Catalana",
                 goals=[Goal(p, "Rōnin FC", mn, "Normal Goal") for p, mn in SCORERS], **kw)


def _renderer(match, total=40.0):
    return ms.ReelRenderer(match, build(match, [], total), 540, 960, total)


def test_every_goal_is_on_the_final_card():
    lines = _renderer(_match())._final_lines()
    assert [text for _, _, text in lines] == [
        "G. Nolla 12', 24', 39'", "M. Pelaz 27'", "Josimar Quintero 30'", "R. Carbó 36'",
        "S. Louah 52', 68', 71'", "N. Louah 74'"]


def test_twelve_scorers_all_get_a_line(monkeypatch):
    """The list is tightened, never cut, and stays above the statistics."""
    m = Match(1, "FT", "A", "B", 12, 0, stats={
        t: {"possession": 50.0, "shots": 9, "shots_on": 3, "corners": 2} for t in ("A", "B")},
        goals=[Goal(f"Goleador {i}", "A", str(i + 1), "Normal Goal") for i in range(12)])
    r = _renderer(m)
    drawn = []
    real = ms._pill_sprite
    monkeypatch.setattr(ms, "_pill_sprite",
                        lambda text, *a, **k: drawn.append(text) or real(text, *a, **k))
    r._final(ms.Image.new("RGBA", (540, 960)), 5.0)
    assert sum(t.startswith("Goleador") for t in drawn) == 12
    assert not any("más" in t for t in drawn)


def test_penalties_and_own_goals_keep_their_mark():
    m = Match(1, "FT", "A", "B", 2, 1, goals=[
        Goal("Uno", "A", "10", "Normal Goal"), Goal("Uno", "A", "50", "Penalty"),
        Goal("Dos", "B", "60", "Own Goal")], cards=[Card("Tres", "B", "80", "Red")])
    assert [text for _, _, text in _renderer(m)._final_lines()] == [
        "Uno 10', 50' pen.", "Dos 60' p.p.", "Tres 80'"]


def test_no_formation_is_printed_for_a_side_nobody_reported_one_for(monkeypatch):
    r = _renderer(_match())
    texts = []
    for name in ("_pill_sprite", "_text_sprite"):
        real = getattr(ms, name)
        monkeypatch.setattr(ms, name, lambda text, *a, _real=real, **k:
                            texts.append(text) or _real(text, *a, **k))
    r._lineup(ms.Image.new("RGBA", (540, 960)), _xi("Rōnin FC"), 3.0)
    assert "ONCE INICIAL" in texts and "Posiciones orientativas" in texts
    assert sum(t.startswith("Jugador") for t in set(texts)) == 11
    texts.clear()
    known = _xi("Rōnin FC")
    known.formation = "4-3-3"
    r._lineup(ms.Image.new("RGBA", (540, 960)), known, 3.0)
    assert "ONCE INICIAL  ·  4-3-3" in texts and "Posiciones orientativas" not in texts


@pytest.mark.parametrize("miss", [
    MissedPenalty("Uno", "San Lorenzo", "80", "saved", "Portero", "Penalty saved. Uno (San "
                  "Lorenzo) right footed shot saved in the top left corner by Portero (R)."),
    MissedPenalty("Uno", "San Lorenzo", "80", "woodwork", description="Penalty missed! Still A "
                  "0, B 0. Uno (San Lorenzo) hits the left post with a right footed shot."),
    MissedPenalty("Uno", "San Lorenzo", "80", "wide"),          # no word on where it went
])
def test_a_whole_reel_renders_with_every_kind_of_scene(miss):
    """Every scene at its start, middle and end: an animation that divides by a
    width, or a target off the pitch, breaks on one frame and loses the video."""
    subs = [Sub(f"Entra {i}", f"Sale {i}", "Rōnin FC" if i % 2 else "San Lorenzo", "63",
                injury=i == 1) for i in range(6)]
    m = _match(subs=subs, missed_pens=[miss], home_lineup=_xi("Rōnin FC"),
               away_lineup=_xi("San Lorenzo"))
    total = 140.0
    scenes = build(m, [], total)
    assert {"lineup", "sub", "miss", "goal"} <= {s.kind for s in scenes}
    r = ms.ReelRenderer(m, scenes, 540, 960, total)
    for s in scenes:
        for t in (s.start, s.start + 0.2, (s.start + s.end) / 2, s.impact or s.start,
                  s.end - 0.01):
            assert r.make_frame(t).shape == (960, 540, 3)
