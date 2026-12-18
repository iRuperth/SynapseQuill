"""The move behind a goal, as the reel draws it.

Asked of the play-by-play, a goal used to come with its assist and the passes
before it, and nothing at all when nobody was credited with one: a goal "after
a corner" showed a lone shot, and a rebound no shot to rebound from. And what
was drawn was a row of faint dots that could not be told from the grass.
"""

import math

import pytest

from pipeline.data_sources import espn
from pipeline.goal_play import parse
from pipeline.match_monitor import Goal, Match
from pipeline.match_scenes import _HOLD, _WAIT, _corner_flag, _legs, _schedule, _shot_spec


def _play(kind, text="", ids=(), scoring=False, xy=(None, None, None, None), mouth=(None, None),
          team="93"):
    return {"type": kind, "text": text, "ids": list(ids), "scoring": scoring, "shootout": False,
            "team": team, "fieldPositionX": xy[0], "fieldPositionY": xy[1],
            "fieldPosition2X": xy[2], "fieldPosition2Y": xy[3], "goalPositionY": mouth[0],
            "goalPositionZ": mouth[1]}


def _geometry(monkeypatch, plays, *goals):
    monkeypatch.setattr(espn, "_plays", lambda slug, event_id: plays)
    m = Match(1, "FT", "Granada", "Athletic Club", 0, len(goals),
              goals=[Goal(p, "Athletic Club", minute, kind) for p, minute, kind in goals])
    return espn.goal_geometry(m, "esp.copa_del_rey")


def test_a_goal_from_a_corner_shows_the_corner_though_nobody_assisted(monkeypatch):
    """Atalanta 4-0 Mjällby, Scamacca at 7': "from very close range following a
    corner", no assist. Samardzic's corner, Zalewski's pass, Éderson's shot that
    was blocked, and the ball Scamacca put away."""
    plays = [_play("Corner Awarded", "Corner, Atalanta. Conceded by Jeppe Kjær."),
             _play("Cross", "Lazar Samardzic (Atalanta) Cross at 7'", ["1"],
                   xy=(99.5, 0.5, 91.2, 35.4)),
             _play("Pass", "Nicola Zalewski (Atalanta) Pass at 7'", ["2"],
                   xy=(93.7, 34.2, 93.1, 46.7)),
             _play("Shot Blocked", "Attempt blocked. Éderson (Atalanta) left footed shot from "
                   "the centre of the box is blocked.", ["3", "2"], xy=(93.1, 46.7, 97.6, 49.1)),
             _play("Assists Shot", "Nicola Zalewski (Atalanta) Assists Shot at 7'", ["2"]),
             _play("Save", "Jesper Gustavsson (Mjällby AIF) Save at 7'", ["9"],
                   xy=(2.4, 50.9, None, None), team="20301"),
             _play("Goal", "Goal! Atalanta 1, Mjällby 0. Gianluca Scamacca (Atalanta) right "
                   "footed shot from very close range to the high centre of the goal following "
                   "a corner.", ["4"], True, (98.3, 49.4, 100, 49.7), (49.7, 21.5))]
    geo = _geometry(monkeypatch, plays, ("Gianluca Scamacca", "7", "Normal Goal"))[0]
    assert [(b["by"], b["cross"], b["shot"]) for b in geo["build"]] == [
        ("Lazar Samardzic", True, False), ("Nicola Zalewski", False, False),
        ("Éderson", False, True)]
    assert geo["assist"] is None
    shot = _shot_spec(parse(plays[-1]["text"]), geo)
    assert _corner_flag(shot) == 34.0             # the right corner, as the scorer faces goal
    assert [leg.kind for leg in _legs(shot)] == ["pass", "carry", "pass", "attempt", "shot"]


def test_a_rebound_shows_the_shot_it_came_back_off(monkeypatch):
    """Granada 0-6 Athletic Club, Robert Navarro at 28': Peio Canales's shot was
    saved and Navarro scored from what was left of it."""
    plays = [_play("Pass", "Mikel Jauregizar (Athletic Club) Pass at 28'", ["1"],
                   xy=(73.3, 59.1, 90.3, 63.1)),
             _play("Shot On Target", "Attempt saved. Peio Canales (Athletic Club) left footed "
                   "shot from the centre of the box is saved.", ["2", "1"],
                   xy=(90.6, 63.0, 98.9, 51.4)),
             _play("Save", "Raúl Lizoain (Granada) Save at 28'", ["9"], xy=(2.1, 48.1, None, None),
                   team="3747"),
             _play("Goal", "Goal! Granada 0, Athletic Club 2. Robert Navarro (Athletic Club) "
                   "right footed shot from the right side of the six yard box to the high centre "
                   "of the goal.", ["3"], True, (98.1, 42.1, 100, 51.5), (51.5, 34.2))]
    build = _geometry(monkeypatch, plays, ("Robert Navarro", "28", "Normal Goal"))[0]["build"]
    assert [(b["by"], b["shot"]) for b in build] == [("Mikel Jauregizar", False),
                                                     ("Peio Canales", True)]


def test_a_penalty_that_came_back_off_the_bar_starts_the_move(monkeypatch):
    """Sant Andreu 1-2 Valencia: Pepelu hit the bar and Hugo Duro scored."""
    plays = [_play("Foul", "Penalty Valencia. Hugo Duro draws a foul in the penalty area.",
                   team="5424"),
             _play("Penalty - Missed", "Penalty missed! Still Sant Andreu 1, Valencia 0. Pepelu "
                   "(Valencia) hits the bar with a right footed shot.", ["1"],
                   xy=(88.5, 50.0, 100.0, 46.4)),
             _play("Goal", "Goal! Sant Andreu 1, Valencia 1. Hugo Duro (Valencia) with an attempt "
                   "from very close range to the bottom left corner.", ["2"], True,
                   (99.1, 51.5, 100, 52.1), (52.1, 1.3))]
    build = _geometry(monkeypatch, plays, ("Hugo Duro", "58", "Normal Goal"))[0]["build"]
    assert [(b["by"], b["shot"]) for b in build] == [("Pepelu", True)]


def test_a_header_that_falls_to_the_scorer_is_named_after_its_man(monkeypatch):
    """"ATTEMPT MISSED. DANI VIVIAN" was what the pitch called him."""
    plays = [_play("Corner Awarded"),
             _play("Cross", "Robert Navarro (Athletic Club) Cross at 8'", ["1"],
                   xy=(99.5, 0.5, 94.5, 41.5)),
             _play("Shot Off Target", "Attempt missed. Dani Vivian (Athletic Club) header from "
                   "the right side of the six yard box misses to the left.", ["2", "1"],
                   xy=(94.5, 41.5, 96.8, 56.1)),
             _play("Goal", "Goal! Granada 0, Athletic Club 1. Beñat Gerenabarrena (Athletic "
                   "Club) right footed shot from the left side of the six yard box to the high "
                   "centre of the goal. Assisted by Dani Vivian following a corner.", ["3", "2"],
                   True, (94.4, 57.0, 100, 51.7), (51.7, 23.4))]
    geo = _geometry(monkeypatch, plays, ("Beñat Gerenabarrena", "8", "Normal Goal"))[0]
    assert [b["by"] for b in geo["build"]] == ["Robert Navarro", "Dani Vivian"]
    assert geo["assist"] == ((94.5, 41.5), (96.8, 56.1))


def test_a_scorer_spelt_two_ways_is_one_man_and_an_assister_is_not_the_scorer(monkeypatch):
    """Mirandés 1-2 Deportivo: "Raúl Martínez Moreno" in the summary, "Raúl
    Martínez" in the commentary, and his goal had no diagram. And Éderson's
    penalty must not be taken for the goal before it, which he assisted."""
    plays = [_play("Goal - Volley", "Goal! Mirandes 1, Deportivo de A Coruña 0. Raúl Martínez "
                   "(Mirandes) right footed shot from the left side of the six yard box to the "
                   "centre of the goal following a corner.", ["1"], True,
                   (96.7, 58.9, 100, 48.2), (48.2, 5.1)),
             _play("Goal", "Goal! Atalanta 2, Mjällby 0. Lazar Samardzic (Atalanta) left footed "
                   "shot from the centre of the box. Assisted by Éderson.", ["2", "3"], True,
                   (86.1, 40.6, 100, 53.9), (53.9, 13.9)),
             _play("Penalty - Scored", "Goal! Atalanta 3, Mjällby 0. Éderson (Atalanta) converts "
                   "the penalty with a right footed shot to the bottom left corner.", ["3"], True,
                   (88.5, 50.0, 100, 52.6), (52.6, 15.8))]
    geo = _geometry(monkeypatch, plays, ("Éderson", "43", "Penalty"),
                    ("Raúl Martínez Moreno", "67", "Normal Goal"))
    assert geo[0]["shot"] == (88.5, 50.0) and geo[0]["build"] == []
    assert geo[1]["shot"] == (96.7, 58.9) and geo[1]["volley"]


def test_a_free_kick_sent_into_the_box_flies(monkeypatch):
    """Bil Nsongo's header for Deportivo: ESPN files the delivery as a "Free
    Kick", and it was drawn along the grass."""
    plays = [_play("Free Kick", "Luismi Cruz (Deportivo) Free Kick at 90'+1'", ["1"],
                   xy=(73.6, 87.6, 91.5, 49.1)),
             _play("Goal - Header", "Goal! Mirandes 1, Deportivo de A Coruña 2. Bil Nsongo "
                   "(Deportivo de A Coruña) header from the centre of the box to the bottom "
                   "right corner. Assisted by Luismi Cruz with a cross following a set piece "
                   "situation.", ["2", "1"], True, (91.5, 49.1, 100, 46.1), (46.1, 10.8))]
    geo = _geometry(monkeypatch, plays, ("Bil Nsongo", "90+1", "Normal Goal"))[0]
    assert geo["cross"] and geo["build"][0]["cross"]
    short = [_play("Free Kick", "A (X) Free Kick at 5'", ["1"], xy=(60.0, 50.0, 66.0, 52.0)),
             _play("Goal", "Goal! X 1, Y 0. B (X) right footed shot.", ["2", "1"], True,
                   (70.0, 50.0, 100, 50.0), (50.0, 5.0))]
    assert not _geometry(monkeypatch, short, ("B", "5", "Normal Goal"))[0]["build"][0]["cross"]


def test_a_move_has_at_most_eight_balls(monkeypatch):
    plays = [_play("Pass", f"P{i} (Athletic Club) Pass at 12'", [str(i)],
                   xy=(50 + i * 2, 50, 52 + i * 2, 50)) for i in range(14)]
    plays.append(_play("Goal", "Goal! Granada 0, Athletic Club 1. Z (Athletic Club) header.",
                       ["99", "13"], True, (80, 50, 100, 50), (50, 10)))
    build = _geometry(monkeypatch, plays, ("Z", "12", "Normal Goal"))[0]["build"]
    assert [b["by"] for b in build] == [f"P{i}" for i in range(6, 14)]


# ── when each ball is played ────────────────────────────────────────────
def _move(passes):
    """A shot from the penalty spot after `passes` balls, each 10 m long."""
    build = [{"from": (50.0 + 10 * i, 50.0), "to": (60.0 + 10 * i, 50.0), "cross": False,
              "by": f"P{i}"} for i in range(passes)]
    geo = {"shot": (50.0 + 10 * passes, 50.0), "mouth": (50.0, 10.0), "volley": False,
           "build": build}
    return _legs(_shot_spec(parse("Goal! A 1, B 0. X (A) right footed shot from the centre of "
                                  "the box to the centre of the goal."), geo))


def test_a_move_ends_as_the_shot_lands_and_fills_the_run_up():
    """Played back to back in the last second, the rest of a seven-second scene
    showed a ball that did not move."""
    legs = _move(3)
    starts, durs = _schedule(legs, 7.0, None)
    assert math.isclose(starts[-1] + durs[-1], 0.0, abs_tol=1e-9)
    assert all(a + d <= b + 1e-9 for a, d, b in zip(starts, durs, starts[1:], strict=False))
    holds = [b - (a + d) for a, d, b in zip(starts, durs, starts[1:], strict=False)]
    assert all(0.4 <= h <= _HOLD + 1e-9 for h in holds)     # each player keeps it a moment
    assert starts[0] >= -(7.0 - 0.35)


def test_a_long_move_in_a_short_scene_is_squeezed_not_cut():
    legs = _move(8)
    starts, durs = _schedule(legs, 3.0, None)
    assert starts[0] >= -3.0 and math.isclose(starts[-1] + durs[-1], 0.0, abs_tol=1e-9)
    assert all(d > 0.15 for d in durs)


@pytest.mark.parametrize("named, at", [(-2.0, -2.0), (-6.5, None)])
def test_the_assist_leaves_on_his_name_unless_the_shout_is_far_off(named, at):
    """Named a second or two before the shout, the assist is played on the name.
    Named at the start of a long sentence it is held back, so the ball does not
    sit at the scorer's feet for five seconds."""
    legs = _move(3)
    starts, durs = _schedule(legs, 7.0, named)
    assist = len(legs) - 2
    if at is not None:
        assert math.isclose(starts[assist], at)
    else:
        wait = starts[-1] - (starts[assist] + durs[assist])
        assert math.isclose(wait, _WAIT) and starts[assist] > named
    assert starts[0] >= -(7.0 - 0.35) - 1e-9
    assert all(a + d <= b + 1e-9 for a, d, b in zip(starts, durs, starts[1:], strict=False))


def test_every_ball_is_drawn_and_the_frame_is_not_empty():
    """A whole goal scene renders with a move that has a corner, a pass, a
    blocked shot and the goal: no leg kind is left without a way to be drawn."""
    from pipeline import match_scenes as ms
    from pipeline.scene_timeline import Scene
    g = Goal("Gianluca Scamacca", "Athletic Club", "7", "Normal Goal",
             "Goal! Granada 0, Athletic Club 1. Gianluca Scamacca (Athletic Club) right footed "
             "shot from very close range to the high centre of the goal following a corner.")
    m = Match(1, "FT", "Granada", "Athletic Club", 0, 1, goals=[g])
    geo = {0: {"shot": (98.3, 49.4), "mouth": (49.7, 21.5), "volley": False, "build": [
        {"from": (99.5, 0.5), "to": (91.2, 35.4), "cross": True, "shot": False, "by": "Samardzic"},
        {"from": (93.7, 34.2), "to": (93.1, 46.7), "cross": False, "shot": False, "by": "Zalewski"},
        {"from": (93.1, 46.7), "to": (97.6, 49.1), "cross": False, "shot": True, "by": "Éderson"}]}}
    scenes = [Scene("hook", 0.0, 2.0), Scene("goal", 2.0, 9.0, event=g, impact=7.5,
                                             score_before=(0, 0), score_after=(0, 1)),
              Scene("final", 9.0, 12.0), Scene("outro", 12.0, 15.0)]
    r = ms.ReelRenderer(m, scenes, 540, 960, 15.0, geometry=geo)
    before, after = r.make_frame(3.0), r.make_frame(8.0)
    assert before.shape == (960, 540, 3) and (before != after).any()
