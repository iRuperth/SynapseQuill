"""The line a reel opens on: which match, where, and how it was settled.

Asked for a hook, the model opened on "¡Qué duelo explosivo…!" and "¡Qué
partidazo de vértigo…!" — words, not the match. The opening is built from the
data, and the starting elevens come right after it.
"""

from pipeline import narrator
from pipeline.lineup_speech import with_elevens
from pipeline.match_monitor import Goal, Lineup, Match, Player
from pipeline.opening_speech import opening_line, with_opening


def _match(**kw):
    return Match(**{**dict(fixture_id=401938072, status="FT", home="FC Cartagena",
                           away="Sevilla", home_goals=1, away_goals=1,
                           venue="Estadio Cartagonova"), **kw})


def test_it_says_which_match_and_where():
    line = opening_line(_match())
    assert line.startswith("Resumen del ") and line.endswith(
        " entre el FC Cartagena y el Sevilla en el Estadio Cartagonova.")


def test_a_venue_is_said_with_its_own_article():
    assert opening_line(_match(venue="El Maulí")).endswith(" en El Maulí.")
    assert opening_line(_match(venue="San Mamés")).endswith(" en el estadio San Mamés.")
    assert opening_line(_match(venue="Ibercaja Estadio")).endswith(" en el Ibercaja Estadio.")
    assert opening_line(_match(venue="")).endswith(" y el Sevilla.")
    assert opening_line(_match(), venue=False).endswith(" y el Sevilla.")


def test_teams_take_their_article_and_y_becomes_e():
    m = Match(1, "FT", "Real Sociedad", "Inter", 2, 0, venue="Reale Arena")
    assert " entre la Real Sociedad y el Inter en el Reale Arena." in opening_line(m)


def test_a_big_score_is_a_partidazo_and_the_rest_vary_plainly():
    assert opening_line(_match(home_goals=4, away_goals=3)).startswith("Resumen del partidazo ")
    kinds = {opening_line(Match(i, "FT", "A", "B", 1, 0)).split()[2] for i in range(12)}
    assert kinds == {"partido", "duelo", "encuentro"}


def test_how_it_was_settled_when_the_score_cannot_say():
    pens = _match(status="PEN", home_pens=0, away_pens=2)
    assert opening_line(pens).endswith(", que ganó el Sevilla en los penaltis.")
    assert opening_line(_match(status="PEN")).endswith(", que se decidió en los penaltis.")
    assert opening_line(_match(status="AET", home_goals=2)).endswith(
        ", que se decidió en la prórroga.")


def test_the_elevens_follow_the_opening_and_the_narrator_starts_at_the_first_event(
        monkeypatch):
    xi = Lineup("FC Cartagena", [[Player("Jhafets Reyes", "Reyes", "1", "G")]])
    m = _match(home_lineup=xi, goals=[Goal("Ejuke", "Sevilla", "20", "Normal Goal")])
    told = with_elevens(with_opening("Al 20, gol de Ejuke, ¡GOOOL! Termina 1-1.", m), m)
    assert told.index("Resumen del") < told.index("Este es el once inicial del FC Cartagena") \
        < told.index("Al 20")
    asked = {}
    monkeypatch.setattr(narrator, "call_llm",
                        lambda messages, **k: asked.setdefault("m", messages) and "ok")
    narrator.narrate(m)
    assert "NO INTRO" in asked["m"][0]["content"]
