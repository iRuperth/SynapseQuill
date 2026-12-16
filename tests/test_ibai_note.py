"""Rōnin FC is Ibai Llanos's club, and the reel says so: beside the club's name
in the opening line, and in a sentence of its own in the description. Nowhere
else — and the fact check still refuses "Ibai" in any other club's video."""

from agents.guardrail import facts_check
from core.competitions import club_note
from pipeline.match_monitor import Match
from pipeline.narrator import _summary_lead
from pipeline.opening_speech import opening_line


def _ronin(home="Rōnin FC", away="CE La Romànica", **kw):
    return Match(**{**dict(fixture_id="ronin-1", status="FT", home=home, away=away,
                           home_goals=3, away_goals=0, venue="Campo Municipal 25 de Septiembre",
                           competition="3ª Catalana."), **kw})


def test_the_club_is_matched_whatever_the_source_calls_it():
    assert club_note("Rōnin FC")["said"] == "el equipo de Ibai"
    assert club_note("RÖNIN FUTBOL CLUB") and not club_note("Real Madrid")


def test_the_opening_says_it_beside_the_name_home_or_away():
    assert opening_line(_ronin()).endswith(
        " entre el Rōnin FC, el equipo de Ibai, y el CE La Romànica en el Campo Municipal "
        "25 de Septiembre.")
    assert opening_line(_ronin(home="PD Pajaril", away="Rōnin FC", venue="Can Pajaril")).endswith(
        " entre el PD Pajaril y el Rōnin FC, el equipo de Ibai, en el estadio Can Pajaril.")
    assert opening_line(_ronin(home="PD Pajaril", away="Rōnin FC", venue="")).endswith(
        " y el Rōnin FC, el equipo de Ibai.")


def test_the_description_says_it_once_and_the_check_accepts_it():
    lead = _summary_lead(_ronin())
    assert lead.endswith("El Rōnin FC es el equipo de Ibai Llanos.")
    text = f"Goleada del Rōnin FC, Rōnin FC 3-0 CE La Romànica\n{lead}"
    assert not any("Ibai" in i or "Llanos" in i
                   for i in facts_check(_ronin(), text, ordered_score=False, summary=True)["issues"])


def test_no_other_club_gets_it():
    madrid = Match(fixture_id="laliga-1", status="FT", home="Real Madrid", away="Sevilla",
                   home_goals=2, away_goals=0)
    assert "Ibai" not in _summary_lead(madrid) and "Ibai" not in opening_line(madrid)
    told = "Real Madrid 2-0 Sevilla. Gran noche, con Ibai Llanos en la grada."
    assert any("Ibai" in i or "Llanos" in i for i in
               facts_check(madrid, told, ordered_score=False, summary=True)["issues"])
