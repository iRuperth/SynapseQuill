"""The data the reel puts on screen beyond the narration.

Stoppage time: ESPN writes "45'+2'", and stripping only the last apostrophe left
"45'+2", which no minute parser reads — so a goal in first-half added time was
sorted after the 90th minute, both in the facts handed to the narrator and in
the comeback check.

The table: ESPN only serves standings as of now. It is shown only when it is
provably the table right after this match, because a wrong league position
stated on screen is worse than no table.
"""

import numpy as np

from pipeline.data_sources import espn
from pipeline.data_sources.espn import _minute, table_after
from pipeline.match_monitor import Card, Goal, Match
from pipeline.narrator import _goal_min


def test_stoppage_time_reads_as_its_half():
    assert _minute({"displayValue": "45'+2'"}, "?") == "45+2"
    assert _minute({"displayValue": "23'"}, "?") == "23"
    assert _minute(None, "?") == "?"
    assert _goal_min("45'+2") == 45      # records saved before the fix


def _row(team, tid, played, rank=1):
    return {"rank": rank, "id": tid, "team": team, "abbr": team[:3].upper(), "flag": "",
            "played": played, "won": 0, "draw": 0, "lost": 0, "gf": 0, "ga": 0,
            "gd": 0, "points": 0}


MATCH = Match(fixture_id="laliga-401882774", status="FT", home="Deportivo",
              away="Athletic Club", home_goals=1, away_goals=1)


def _patch(monkeypatch, rows, schedules):
    monkeypatch.setattr(espn, "standings", lambda slug, max_age=None: rows)
    monkeypatch.setattr(espn, "_completed_fixtures", lambda slug, tid: schedules[tid])


def test_the_table_is_shown_when_it_has_counted_this_match(monkeypatch):
    rows = [_row("Athletic Club", "93", 16), _row("Deportivo", "90", 16, 2)]
    _patch(monkeypatch, rows, {"93": ["x"] * 15 + ["401882774"],
                               "90": ["y"] * 15 + ["401882774"]})
    assert table_after(MATCH, "esp.1") == rows


def test_no_table_once_a_side_has_played_again(monkeypatch):
    """A re-render days later: the table is right, but not about this match."""
    rows = [_row("Athletic Club", "93", 17), _row("Deportivo", "90", 16, 2)]
    _patch(monkeypatch, rows, {"93": ["x"] * 15 + ["401882774", "later"],
                               "90": ["y"] * 15 + ["401882774"]})
    assert table_after(MATCH, "esp.1") == []


def test_no_table_before_it_has_counted_the_result(monkeypatch):
    """Straight after full time: the match is in the schedule, not yet in the table."""
    rows = [_row("Athletic Club", "93", 15), _row("Deportivo", "90", 15, 2)]
    _patch(monkeypatch, rows, {"93": ["x"] * 15 + ["401882774"],
                               "90": ["y"] * 15 + ["401882774"]})
    assert table_after(MATCH, "esp.1") == []


def test_no_table_for_a_team_it_does_not_list(monkeypatch):
    """A cup tie against a lower-division side."""
    _patch(monkeypatch, [_row("Athletic Club", "93", 16)], {"93": ["401882774"]})
    assert table_after(MATCH, "esp.1") == []


def test_a_request_that_fails_once_is_asked_again(monkeypatch):
    """Al Fayha 2-4 Al Nassr lost its table to one ESPN timeout."""
    rows = [_row("Athletic Club", "93", 16), _row("Deportivo", "90", 16, 2)]
    _patch(monkeypatch, rows, {"93": ["x"] * 15 + ["401882774"],
                               "90": ["y"] * 15 + ["401882774"]})
    calls = []

    def flaky(slug, max_age=None):
        calls.append(slug)
        if len(calls) == 1:
            raise TimeoutError("Read timed out")
        return rows
    monkeypatch.setattr(espn, "standings", flaky)
    monkeypatch.setattr(espn, "_TABLE_RETRY_WAITS", (0, 0))
    assert table_after(MATCH, "esp.1") == rows and len(calls) == 2


def test_a_source_that_never_answers_leaves_the_table_out(monkeypatch, capsys):
    _patch(monkeypatch, [], {})
    monkeypatch.setattr(espn, "standings", lambda slug, max_age=None: (_ for _ in ()).throw(
        TimeoutError("Read timed out")))
    monkeypatch.setattr(espn, "_TABLE_RETRY_WAITS", (0, 0))
    assert table_after(MATCH, "esp.1") == []
    assert "league table left out" in capsys.readouterr().out


def test_the_reel_renders_every_scene_without_the_network():
    """No crest URLs (a lower-tier feed): badges stand in, nothing is fetched."""
    from pipeline.match_scenes import ReelRenderer
    from pipeline.scene_timeline import build

    m = Match(fixture_id=1, status="FT", home="Rōnin FC", away="Vallirana B",
              home_goals=2, away_goals=1,
              goals=[Goal("Ana Pérez", "Rōnin FC", "12", "Normal Goal",
                          "Goal! Rōnin FC 1, Vallirana B 0. Ana Pérez (Rōnin FC) right "
                          "footed shot from outside the box to the top left corner."),
                     Goal("Bea Ruiz", "Rōnin FC", "40", "Own Goal"),
                     Goal("Cris Gil", "Rōnin FC", "77", "Penalty")],
              cards=[Card("Dani Sol", "Vallirana B", "60", "Red")])
    scenes = build(m, [], 24.0)
    r = ReelRenderer(m, scenes, 1080, 1920, 24.0)
    for sc in scenes:
        for t in (sc.start + 0.05, (sc.start + sc.end) / 2, sc.end - 0.05):
            frame = r.make_frame(t)
            assert frame.shape == (1920, 1080, 3) and frame.dtype == np.uint8


def test_effects_round_off_instead_of_clipping():
    from pipeline.sfx import soft_limit
    x = np.array([[0.5, -0.5], [1.4, -2.0]])
    y = soft_limit(x)
    assert np.allclose(y[0], x[0])               # under the knee: untouched
    assert np.all(np.abs(y) < 1.0)


def _play(kind, text="", ids=(), scoring=False, xy=(None, None, None, None), mouth=(None, None)):
    return {"type": kind, "text": text, "ids": list(ids), "scoring": scoring, "shootout": False,
            "fieldPositionX": xy[0], "fieldPositionY": xy[1], "fieldPosition2X": xy[2],
            "fieldPosition2Y": xy[3], "goalPositionY": mouth[0], "goalPositionZ": mouth[1]}


def test_the_assist_is_the_assisters_last_ball_before_the_goal(monkeypatch):
    """Gerard Martín's header: Pedri's cross from the left byline to the spot he
    headed it from, taken from the full play-by-play."""
    plays = [_play("Pass", ids=["250465"], xy=(60, 70, 80, 85)),
             _play("Corner Awarded"),
             _play("Cross", ids=["250465"], xy=(90.9, 82.4, 92.1, 55.5)),
             _play("Goal - Header", "Goal! Barcelona 1, Villarreal 2. Gerard Martín (Barcelona) "
                   "header from the centre of the box to the top right corner.",
                   ids=["312015", "250465"], scoring=True, xy=(92.1, 55.5, 100, 47.4),
                   mouth=(47.4, 22.2)),
             _play("Own Goal", "Own Goal by Pau Navarro, Villarreal.", ids=["368878"],
                   scoring=True, xy=(96.9, 49.6, 100, 46.4))]
    monkeypatch.setattr(espn, "_plays", lambda slug, event_id: plays)
    m = Match(fixture_id="laliga-401882804", status="FT", home="Barcelona", away="Villarreal",
              home_goals=2, away_goals=0,
              goals=[Goal("Gerard Martín", "Barcelona", "57", "Normal Goal"),
                     Goal("Pau Navarro", "Barcelona", "67", "Own Goal")])
    geo = espn.goal_geometry(m, "esp.1")
    assert list(geo) == [0]                      # the own goal is not drawn
    assert geo[0]["shot"] == (92.1, 55.5) and geo[0]["mouth"] == (47.4, 22.2)
    assert geo[0]["assist"] == ((90.9, 82.4), (92.1, 55.5)) and geo[0]["cross"]


def test_no_assist_is_drawn_when_the_play_by_play_has_none(monkeypatch):
    plays = [_play("Goal", "Goal! Barcelona 0, Villarreal 1. Tajon Buchanan (Villarreal) right "
                   "footed shot from outside the box to the bottom right corner.",
                   ids=["284769"], scoring=True, xy=(75.1, 47.0, 100, 47.5), mouth=(47.5, 13.9))]
    monkeypatch.setattr(espn, "_plays", lambda slug, event_id: plays)
    m = Match(fixture_id=1, status="FT", home="Barcelona", away="Villarreal", home_goals=0,
              away_goals=1, goals=[Goal("Tajon Buchanan", "Villarreal", "5", "Normal Goal")])
    assert espn.goal_geometry(m, "esp.1")[0]["assist"] is None


def test_a_short_corner_is_drawn_from_the_flag(monkeypatch):
    """Gerard Martín's header came from a SHORT corner: João Cancelo played it
    from the flag to Pedri, who crossed. ESPN credits only Pedri's cross as the
    assist, so drawing the assist alone showed a cross from out wide and no
    corner at all; the move is walked back to the corner kick."""
    plays = [_play("Corner Awarded", "Corner, Barcelona. Conceded by Pau Navarro."),
             _play("Pass", "João Cancelo (Barcelona) Pass at 57'", ids=["1"],
                   xy=(99.5, 99.5, 90.9, 82.4)),
             _play("Cross", "Pedri (Barcelona) Cross at 57'", ids=["250465"],
                   xy=(90.9, 82.4, 92.1, 55.5)),
             _play("Goal - Header", "Goal! Barcelona 1, Villarreal 2. Gerard Martín (Barcelona) "
                   "header from the centre of the box to the top right corner.",
                   ids=["312015", "250465"], scoring=True, xy=(92.1, 55.5, 100, 47.4),
                   mouth=(47.4, 22.2))]
    monkeypatch.setattr(espn, "_plays", lambda slug, event_id: plays)
    m = Match(fixture_id=1, status="FT", home="Barcelona", away="Villarreal", home_goals=1,
              away_goals=0, goals=[Goal("Gerard Martín", "Barcelona", "57", "Normal Goal")])
    build = espn.goal_geometry(m, "esp.1")[0]["build"]
    assert [(b["by"], b["from"], b["cross"]) for b in build] == [
        ("João Cancelo", (99.5, 99.5), False), ("Pedri", (90.9, 82.4), True)]


def test_a_move_is_not_chained_across_the_other_sides_touch(monkeypatch):
    plays = [_play("Pass", "A (Barcelona) Pass at 10'", ids=["1"], xy=(70, 50, 80, 60)),
             {**_play("Clear", "B (Villarreal) Clear at 10'", ids=["9"], xy=(20, 40, None, None)),
              "team": "102"},
             _play("Pass", "C (Barcelona) Pass at 10'", ids=["3"], xy=(80, 60, 90, 50)),
             _play("Goal", "Goal! Barcelona 1, Villarreal 0. D (Barcelona) right footed shot.",
                   ids=["4", "3"], scoring=True, xy=(90, 50, 100, 50))]
    for p in plays:
        p.setdefault("team", "83")
    plays[1]["team"] = "102"
    monkeypatch.setattr(espn, "_plays", lambda slug, event_id: plays)
    m = Match(fixture_id=1, status="FT", home="Barcelona", away="Villarreal", home_goals=1,
              away_goals=0, goals=[Goal("D", "Barcelona", "10", "Normal Goal")])
    assert [b["by"] for b in espn.goal_geometry(m, "esp.1")[0]["build"]] == ["C"]


def test_the_camera_follows_where_the_move_and_the_strike_come_from():
    """A kick from the corner flag plants the flag on that corner; a move from
    the back is shown on the whole pitch and cut to the attacking half on the
    ball that crosses the halfway line; a strike from beyond 38 m is drawn on
    the whole pitch throughout."""
    from pipeline.goal_play import parse
    from pipeline.match_scenes import _DEEP, _corner_flag, _legs, _shot_spec, _shots_cut

    header = parse("Goal! A 1, B 0. X (A) header from the centre of the box to the top "
                   "right corner. Assisted by Pedri with a cross following a corner.")
    corner = {"shot": (92.1, 55.5), "mouth": (47.4, 22.2), "volley": False,
              "build": [{"from": (99.5, 99.5), "to": (90.9, 82.4), "cross": False, "by": "Cancelo"},
                        {"from": (90.9, 82.4), "to": (92.1, 55.5), "cross": True, "by": "Pedri"}]}
    shot = _shot_spec(header, corner)
    assert _corner_flag(shot) == -34.0 and _shots_cut(_legs(shot)) is None

    left = parse("Goal! A 1, B 0. X (A) left footed shot from the centre of the box to the "
                 "bottom left corner. Assisted by Yamal.")
    back = {"shot": (86.2, 57.3), "mouth": (52.9, 4.4), "volley": False,
            "build": [{"from": (40.0, 30.0), "to": (60.0, 15.0), "cross": False, "by": "Pedri"},
                      {"from": (60.0, 15.0), "to": (86.0, 28.6), "cross": False, "by": "Raphinha"},
                      {"from": (86.0, 28.6), "to": (86.2, 57.3), "cross": False, "by": "Yamal"}]}
    move = _shot_spec(left, back)
    assert _shots_cut(_legs(move)) == 0           # Pedri's ball crosses halfway

    lob = parse("Goal! A 1, B 0. X (A) left footed shot from more than 35 yards to the top "
                "left corner.")
    deep = _shot_spec(lob, {"shot": (7.0, 48.0), "mouth": (53.5, 31.0), "volley": False,
                            "build": []})
    assert _corner_flag(deep) is None and deep.start[1] > _DEEP


def test_the_cover_is_the_result_not_a_frame_of_the_match():
    """The Short's thumbnail used to be whatever frame YouTube picked — a
    yellow card mid-transition. The cover is drawn from the result instead."""
    from pipeline.match_scenes import ReelRenderer
    from pipeline.scene_timeline import build

    m = Match(fixture_id=1, status="FT", home="Real Madrid", away="Osasuna",
              home_goals=5, away_goals=0, home_colors=("ffffff",), away_colors=("C8102E",))
    r = ReelRenderer(m, build(m, [], 20.0), 1080, 1920, 20.0)
    cover = r.thumbnail()
    assert cover.size == (1080, 1920) and cover.mode == "RGB"


def test_a_published_items_cover_is_cleaned_up_with_its_video(tmp_path):
    from core.brand_config import BrandProfile
    from pipeline.upload_manager import _local_artifacts

    cfg = BrandProfile("laliga_es")
    paths = _local_artifacts(cfg, "match_laliga-1", {})
    assert cfg.VIDEO_DIR / "match_laliga-1.jpg" in paths


def test_every_viewer_reads_the_title_and_description_in_spanish():
    """YouTube machine-translates a video's title and description into each
    viewer's app language; a creator-supplied version for that language wins,
    so every common one gets the Spanish original."""
    from core.brand_config import BrandProfile
    from pipeline.publishers import localized_snippet

    language, localizations = localized_snippet(BrandProfile("laliga_es"), "Título", "Texto")
    assert language == {"defaultLanguage": "es", "defaultAudioLanguage": "es"}
    assert {"es", "en", "pt"} <= set(localizations)
    assert all(v == {"title": "Título", "description": "Texto"} for v in localizations.values())
