"""Our man of the match, picked from the data: who it is, what is said (his name,
never his goals), where it is said, and the band the final card gives him."""

import pipeline.match_scenes as ms
from pipeline.data_sources.espn import _player_stats
from pipeline.match_monitor import Card, Goal, Match, MissedPenalty
from pipeline.mvp import mvp_of, mvp_sentence, why_shown, with_mvp
from pipeline.scene_timeline import build


def _match(home_goals, away_goals, goals=(), **kw):
    return Match(fixture_id=1, status="FT", home="Real Zaragoza", away="Barcelona",
                 home_goals=home_goals, away_goals=away_goals,
                 goals=[Goal(p, t, mn, kind) for p, t, mn, kind in goals], **kw)


ZARAGOZA = _match(0, 3, [("Gabriel Jesus", "Barcelona", "20", "Normal Goal"),
                         ("Raphinha", "Barcelona", "55", "Normal Goal"),
                         ("Gabriel Jesus", "Barcelona", "80", "Normal Goal")])


def test_the_best_by_goals_and_assists():
    assert mvp_sentence(ZARAGOZA) == "Y nuestro MVP es Gabriel Jesus."
    m = _match(0, 3, [("Gabriel Jesus", "Barcelona", "20", "Normal Goal"),
                      ("Raphinha", "Barcelona", "55", "Normal Goal"),
                      ("Gabriel Jesus", "Barcelona", "80", "Normal Goal")],
               player_stats={"Raphinha": {"team": "Barcelona", "assists": 2, "shots_on": 1}})
    mvp = mvp_of(m)
    assert (mvp.player, mvp.team) == ("Raphinha", "Barcelona")
    assert mvp_sentence(m) == "Y nuestro MVP es Raphinha."
    assert why_shown(mvp) == ["1 GOL", "2 ASISTENCIAS"]


def test_a_keeper_who_kept_his_side_in_it():
    m = _match(1, 1, [("Javi Hernandez", "Real Zaragoza", "30", "Normal Goal"),
                      ("Ilaix Moriba", "Barcelona", "70", "Normal Goal")],
               player_stats={"Andrei Radu": {"team": "Barcelona", "saves": 5, "conceded": 1},
                             "Ángel Fortuño": {"team": "Real Zaragoza", "saves": 3,
                                               "conceded": 1}})
    assert mvp_sentence(m) == "Y nuestro MVP es Andrei Radu."
    clean = _match(0, 0, player_stats={"Fortuño": {"team": "Real Zaragoza", "saves": 6,
                                                   "conceded": 0}})
    assert mvp_sentence(clean) == "Y nuestro MVP es Fortuño."
    assert why_shown(mvp_of(clean)) == ["6 PARADAS", "PORTERÍA A CERO"]


def test_level_scorers_go_to_the_winning_goal_or_to_nobody():
    """Zamora CF 0-3 Real Betis: three scorers of one goal each, and the MVP is
    the one who put Betis ahead for good. A draw between two alike has none."""
    three = _match(0, 3, [("A", "Barcelona", "10", "Normal Goal"),
                          ("B", "Barcelona", "50", "Normal Goal"),
                          ("C", "Barcelona", "70", "Normal Goal")])
    assert mvp_of(three).player == "A"
    comeback = _match(2, 3, [("Z1", "Real Zaragoza", "5", "Normal Goal"),
                             ("Z2", "Real Zaragoza", "15", "Normal Goal"),
                             ("A", "Barcelona", "50", "Normal Goal"),
                             ("B", "Barcelona", "60", "Normal Goal"),
                             ("C", "Barcelona", "89", "Normal Goal")])
    assert mvp_of(comeback).player == "C"
    level = _match(1, 1, [("Z1", "Real Zaragoza", "5", "Normal Goal"),
                          ("A", "Barcelona", "50", "Normal Goal")])
    assert mvp_of(level) is None and with_mvp("Termina 1-1.", level) == "Termina 1-1."


def test_a_red_card_an_own_goal_or_a_missed_penalty_count_against():
    m = _match(0, 3, [("Gabriel Jesus", "Barcelona", "20", "Normal Goal"),
                      ("Gabriel Jesus", "Barcelona", "40", "Normal Goal"),
                      ("Raphinha", "Barcelona", "55", "Normal Goal")],
               cards=[Card("Gabriel Jesus", "Barcelona", "60", "Red")],
               player_stats={"Raphinha": {"team": "Barcelona", "assists": 1}})
    assert mvp_of(m).player == "Raphinha"
    m.cards = []
    m.missed_pens = [MissedPenalty("Gabriel Jesus", "Barcelona", "70", "saved")]
    assert mvp_of(m).player == "Raphinha"
    own = _match(0, 1, [("Clemente", "Real Zaragoza", "33", "Own Goal")])
    assert mvp_of(own) is None


def test_nothing_but_goals_for_the_catalan_tiers():
    ronin = Match(fixture_id="ronin-1", status="FT", home="Rōnin FC", away="San Lorenzo",
                  home_goals=10, away_goals=0, goals=[
                      *(Goal("G. Nolla", "Rōnin FC", mn, "Normal Goal") for mn in ("12", "24", "39")),
                      *(Goal(f"Scorer {k}", "Rōnin FC", str(40 + k), "Normal Goal")
                        for k in range(7))])
    assert mvp_sentence(ronin) == "Y nuestro MVP es G. Nolla."


def test_said_before_the_question_and_the_call_to_action():
    script = ("Al 20, Gabriel Jesus abre la lata. Al 80, Gabriel Jesus firma el doblete. "
              "Y termina 0-3 en La Romareda. ¿Qué les pareció la victoria? ¡Déjanos tu "
              "opinión en los comentarios y suscríbete!")
    assert with_mvp(script, ZARAGOZA) == (
        "Al 20, Gabriel Jesus abre la lata. Al 80, Gabriel Jesus firma el doblete. "
        "Y termina 0-3 en La Romareda. Y nuestro MVP es Gabriel Jesus. "
        "¿Qué les pareció la victoria? ¡Déjanos tu opinión en los comentarios y suscríbete!")
    assert with_mvp("Y termina 0-3 en La Romareda.", ZARAGOZA) == (
        "Y termina 0-3 en La Romareda. Y nuestro MVP es Gabriel Jesus.")


def _cues(*sentences):
    cues, t = [], 0.0
    for sentence in sentences:
        d = len(sentence.split()) / 2.8
        cues.append({"start": t, "end": t + d, "text": sentence})
        t += d + 0.25
    return cues, t


def test_the_final_card_is_up_when_he_is_named_and_no_goal_moves_to_him():
    told = ("Resumen del partido entre el Real Zaragoza y el Barcelona.",
            "Al 20, Gabriel Jesus define cruzado, ¡GOOOL!",
            "Al 55, Raphinha marca el segundo.",
            "Al 80, Gabriel Jesus remata de cabeza, ¡GOOOL!",
            "Y nuestro MVP es Gabriel Jesus.",
            "¿Qué les pareció la victoria?",
            "¡Déjanos tu opinión en los comentarios y suscríbete!")
    cues, total = _cues(*told)
    scenes = build(ZARAGOZA, cues, total)
    goals = [sc for sc in scenes if sc.kind == "goal"]
    final = next(sc for sc in scenes if sc.kind == "final")
    mvp_at = cues[4]["start"]
    assert all(sc.start < cues[4]["start"] for sc in goals)
    assert final.start <= mvp_at and abs(final.mvp_at - (mvp_at - 0.25)) < 0.05
    assert final.end > mvp_at + 2


def test_the_band_is_drawn_on_the_final_card_only_with_an_mvp(monkeypatch):
    drawn = []
    real = ms._pill_sprite
    monkeypatch.setattr(ms, "_pill_sprite",
                        lambda text, *a, **k: drawn.append(text) or real(text, *a, **k))
    for match in (ZARAGOZA, _match(1, 1, [("Z1", "Real Zaragoza", "5", "Normal Goal"),
                                          ("A", "Barcelona", "50", "Normal Goal")])):
        r = ms.ReelRenderer(match, build(match, [], 40.0), 540, 960, 40.0)
        final = next(sc for sc in r.scenes if sc.kind == "final")
        r._final(ms.Image.new("RGBA", (540, 960)), final, 5.0)
    assert drawn.count("NUESTRO MVP") == 1


def test_espn_rosters_give_who_played_their_numbers():
    summary = {"rosters": [{"team": {"displayName": "Celta Vigo"}, "roster": [
        {"athlete": {"displayName": "Andrei Radu"}, "starter": True, "stats": [
            {"name": "saves", "value": 5.0}, {"name": "goalsConceded", "value": 1.0},
            {"name": "foulsCommitted", "value": 0.0}]},
        {"athlete": {"displayName": "Williot Swedberg"}, "starter": False, "subbedIn": True,
         "stats": [{"name": "goalAssists", "value": 1.0}, {"name": "shotsOnTarget", "value": 0.0}]},
        {"athlete": {"displayName": "Altay Bayindir"}, "starter": False, "subbedIn": False,
         "stats": [{"name": "saves", "value": 0.0}]}]}]}
    assert _player_stats(summary) == {
        "Andrei Radu": {"team": "Celta Vigo", "saves": 5, "conceded": 1},
        "Williot Swedberg": {"team": "Celta Vigo", "assists": 1, "shots_on": 0}}
