"""A club's name must reach the narration spelled as the data spells it.

A published reel opened "Real Madrid contra Osadilla" for Osasuna: a lone
capitalised word is exempt from the invented-name check, so a mangled club name
walked past every layer and the voice read it aloud in the very first line.
"""

from agents.guardrail import _garbled_team_issues
from pipeline.match_monitor import Match

MATCH = Match(fixture_id=1, status="FT", home="Real Madrid", away="Osasuna",
              home_goals=5, away_goals=0, venue="Estadio Santiago Bernabéu")


def test_a_mangled_club_name_is_caught():
    text = "¡Qué espectáculo en el Bernabéu, Real Madrid contra Osadilla, un duelo sin dudas!"
    [issue] = _garbled_team_issues(MATCH, text)
    assert "Osadilla" in issue and "Osasuna" in issue


def test_the_clubs_their_fans_and_their_nicknames_pass():
    text = ("Gran noche para el Real Madrid ante Osasuna. La afición Madridista lo celebró "
            "y los Osasunistas aplaudieron; los Merengues dominaron de principio a fin.")
    assert _garbled_team_issues(MATCH, text) == []


def test_an_opening_capital_is_not_read_as_a_club():
    text = "Madre mía, qué golazo. Real Madrid 5, Osasuna 0."
    assert _garbled_team_issues(MATCH, text) == []


def test_short_club_names_pass():
    barca = Match(fixture_id=2, status="FT", home="Barcelona", away="Atlético Madrid",
                  home_goals=1, away_goals=0)
    text = "Victoria del Barça ante el Atleti en un partido muy cerrado."
    assert _garbled_team_issues(barca, text) == []
