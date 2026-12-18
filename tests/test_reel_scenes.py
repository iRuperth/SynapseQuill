"""What the new scenes put on screen, and what the final card no longer hides.

Rōnin FC 10-0 San Lorenzo closed on five goals and "+5 más": the card that sums
the match up left out half of it.
"""

import pytest

from pipeline import match_scenes as ms
from pipeline.lineups import rows_by_formation, rows_by_number
from pipeline.match_monitor import Card, Goal, Lineup, Match, MissedPenalty, Player, Sub
from pipeline.scene_timeline import Scene, build

SCORERS = [("G. Nolla", "12"), ("G. Nolla", "24"), ("M. Pelaz", "27"), ("Josimar Quintero", "30"),
           ("R. Carbó", "36"), ("G. Nolla", "39"), ("S. Louah", "52"), ("S. Louah", "68"),
           ("S. Louah", "71"), ("N. Louah", "74")]


def _xi(team):
    return Lineup(team, rows_by_number([Player(f"Player {n}", f"Player {n}", str(n))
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
        goals=[Goal(f"Scorer {i}", "A", str(i + 1), "Normal Goal") for i in range(12)])
    r = _renderer(m)
    drawn = []
    real = ms._pill_sprite
    monkeypatch.setattr(ms, "_pill_sprite",
                        lambda text, *a, **k: drawn.append(text) or real(text, *a, **k))
    final = next(sc for sc in r.scenes if sc.kind == "final")
    r._final(ms.Image.new("RGBA", (540, 960)), final, 5.0)
    assert sum(t.startswith("Scorer") for t in drawn) == 12
    assert not any("más" in t for t in drawn)


def test_penalties_and_own_goals_keep_their_mark():
    m = Match(1, "FT", "A", "B", 2, 1, goals=[
        Goal("One", "A", "10", "Normal Goal"), Goal("One", "A", "50", "Penalty"),
        Goal("Two", "B", "60", "Own Goal")], cards=[Card("Three", "B", "80", "Red")])
    assert [text for _, _, text in _renderer(m)._final_lines()] == [
        "One 10', 50' pen.", "Two 60' p.p.", "Three 80'"]


def test_no_formation_is_printed_for_a_side_nobody_reported_one_for(monkeypatch):
    r = ms.ReelRenderer(_match(), [Scene("hook", 0.0, 5.0)], 1080, 1920, 5.0)
    texts = []
    for name in ("_pill_sprite", "_text_sprite"):
        real = getattr(ms, name)
        monkeypatch.setattr(ms, name, lambda text, *a, _real=real, **k:
                            texts.append(text) or _real(text, *a, **k))
    r._lineup(ms.Image.new("RGBA", (1080, 1920)), _xi("Rōnin FC"), 3.0)
    assert "ONCE INICIAL" in texts and "Posiciones orientativas" in texts
    assert sum(t.startswith("Player") for t in set(texts)) == 11
    texts.clear()
    known = _xi("Rōnin FC")
    known.formation = "4-3-3"
    for i, p in enumerate(known.players, 1):
        p.place = i
    r._lineup(ms.Image.new("RGBA", (1080, 1920)), known, 3.0)
    assert "ONCE INICIAL  ·  1-4-3-3" in texts and "Posiciones orientativas" not in texts


@pytest.mark.parametrize("miss", [
    MissedPenalty("One", "San Lorenzo", "80", "saved", "Keeper", "Penalty saved. One (San "
                  "Lorenzo) right footed shot saved in the top left corner by Keeper (R)."),
    MissedPenalty("One", "San Lorenzo", "80", "woodwork", description="Penalty missed! Still A "
                  "0, B 0. One (San Lorenzo) hits the left post with a right footed shot."),
    MissedPenalty("One", "San Lorenzo", "80", "wide"),          # no word on where it went
])
def test_a_whole_reel_renders_with_every_kind_of_scene(miss):
    """Every scene at its start, middle and end: an animation that divides by a
    width, or a target off the pitch, breaks on one frame and loses the video."""
    subs = [Sub(f"On {i}", f"Off {i}", "Rōnin FC" if i % 2 else "San Lorenzo", "63",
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


def _placed(formation, *positions):
    """Where each position of a formation is drawn, as {position: (x, y)}."""
    players = [Player(p, p, str(i), p) for i, p in enumerate(positions)]
    xi = Lineup("Rōnin FC", rows_by_formation(players, formation), formation)
    r = _renderer(_match())
    _, pitch, _ = r._xi_pitch((500, 420))
    slots, _, _ = r._xi_slots(xi, pitch, 500, 420)
    return {p.position: (x, y) for p, x, y, _ in slots}


def test_each_position_is_drawn_where_it_plays():
    """Up the screen is forward. Left is left, full backs stand ahead of their
    centre backs and the strikers ahead of everybody."""
    at = _placed("4-4-2", "G", "RB", "LB", "CM-R", "CD-R", "CD-L", "RM", "CM-L", "CF-L", "CF-R",
                 "LM")
    x = {k: v[0] for k, v in at.items()}
    y = {k: v[1] for k, v in at.items()}
    assert x["LB"] < x["CD-L"] < x["CD-R"] < x["RB"]
    assert x["LM"] < x["CM-L"] < x["CM-R"] < x["RM"] and x["CF-L"] < x["CF-R"]
    assert y["G"] > y["CD-L"] > y["LB"] > y["CM-L"] > y["LM"] > y["CF-L"]


def test_wing_backs_step_out_of_a_line_of_five():
    at = _placed("5-4-1", "G", "RB", "LB", "CD-L", "CD", "CD-R", "RM", "CM-R", "F", "CM-L", "LM")
    assert at["LB"][1] == at["RB"][1] < at["CD-L"][1] == at["CD"][1]
    assert at["CM-L"][1] < at["LB"][1]                  # and stay behind the midfield


def test_the_line_being_read_out_is_named_on_the_pitch(monkeypatch):
    """Thirteen seconds of an eleven were one still picture: the corner of the
    pitch now says which line the voice has got to. Only for a formation
    somebody reported, and only when the eleven is read out."""
    r = ms.ReelRenderer(_match(), [Scene("hook", 0.0, 5.0)], 1080, 1920, 5.0)
    texts = []
    real = ms._pill_sprite
    monkeypatch.setattr(ms, "_pill_sprite",
                        lambda text, *a, **k: texts.append(text) or real(text, *a, **k))
    xi = Lineup("Rōnin FC", rows_by_formation(
        [Player(f"Player {n}", f"Player {n}", str(n), place=n) for n in range(1, 12)],
        "4-2-3-1"), "4-2-3-1")
    named = [2.0 + k for k in range(11)]             # the keeper at 2 s, a name a second

    def shown(lt, times=named, side=xi):
        texts.clear()
        r._lineup(ms.Image.new("RGBA", (1080, 1920)), side, lt, times)
        return [t for t in texts if t in ("PORTERÍA", "DEFENSA", "CENTRO DEL CAMPO",
                                          "MEDIAPUNTA", "ATAQUE")]

    assert shown(1.0) == []                                     # nobody called yet
    assert shown(2.2) == ["PORTERÍA"]
    assert shown(4.0) == ["DEFENSA"]
    assert shown(7.5) == ["CENTRO DEL CAMPO"]
    assert shown(10.0) == ["MEDIAPUNTA"]
    assert shown(12.5) == ["ATAQUE"]
    assert shown(12.5, times=[]) == []                          # shown, not read out
    assert shown(12.5, side=Lineup("Rōnin FC", xi.rows)) == []  # no formation reported


def test_a_shirt_waits_faint_until_its_player_is_named(monkeypatch):
    r = _renderer(_match())
    drawn = {}
    real = ms._blit
    shirts = {}
    make = ms._shirt_sprite
    monkeypatch.setattr(ms, "_shirt_sprite", lambda number, *a: shirts.setdefault(
        id(sprite := make(number, *a)), (number, sprite))[1])
    monkeypatch.setattr(ms, "_blit", lambda img, spr, *a, alpha=1.0, **k: (
        drawn.__setitem__(shirts[id(spr)][0], alpha) if id(spr) in shirts else None,
        real(img, spr, *a, alpha=alpha, **k)))
    xi = _xi("Rōnin FC")
    r._lineup(ms.Image.new("RGBA", (540, 960)), xi, 5.0, [1.0 + k for k in range(11)])
    order = [p.number for p in xi.players]
    assert all(drawn[n] == 1.0 for n in order[:4])
    assert all(abs(drawn[n] - ms._XI_WAITING) < 1e-6 for n in order[5:])
