"""Cristiano Ronaldo's club and Leo Messi's: every match of theirs is filmed, in
every competition, and nothing else of those leagues; the reel says whose team
it is, the description writes it, and the hashtags carry their names."""

from agents.guardrail import facts_check
from core import competitions
from pipeline.data_sources.multi import Leg
from pipeline.match_monitor import Goal, Match
from pipeline.narrator import _summary_lead, build_tags
from pipeline.opening_speech import opening_line


def _legs():
    return next(p["legs"] for p in competitions.COMPETITIONS.values() if p.get("legs"))


def test_every_competition_of_both_clubs_is_a_leg_for_them_alone():
    legs = {leg["key"]: leg for leg in _legs()}
    for key, slug, club in (("alnassr", "ksa.1", "Al Nassr"),
                            ("alnassrcopa", "ksa.kings.cup", "Al Nassr"),
                            ("alnassrasia", "afc.champions", "Al Nassr"),
                            ("intermiami", "usa.1", "Inter Miami"),
                            ("intermiamicup", "concacaf.leagues.cup", "Inter Miami"),
                            ("intermiamiconcacaf", "concacaf.champions", "Inter Miami")):
        assert legs[key]["espn_slug"] == slug and legs[key]["teams"] == [club]
        assert legs[key]["since"] == "2026-12-16"
    saudi = Leg("alnassr", None, competitions.CRISTIANO)
    assert saudi.wants(Match(fixture_id=1, status="FT", home="Al Fayha", away="Al Nassr",
                             home_goals=1, away_goals=2))
    assert not saudi.wants(Match(fixture_id=2, status="FT", home="Al Hilal", away="Al Ittihad",
                                 home_goals=1, away_goals=1))
    mls = Leg("intermiami", None, competitions.MESSI)
    assert mls.wants(Match(fixture_id=3, status="FT", home="Inter Miami CF", away="LAFC",
                           home_goals=2, away_goals=0))


def test_each_competition_goes_out_under_its_own_name():
    for name, name_es, tag in (("Saudi Pro League", "Saudi Pro League", "#SaudiProLeague"),
                               ("Saudi King's Cup", "Copa del Rey saudí", "#KingsCup"),
                               ("AFC Champions League Elite", "Champions asiática",
                                "#AFCChampionsLeague"),
                               ("MLS", "MLS", "#MLS"),
                               ("Leagues Cup", "Leagues Cup", "#LeaguesCup"),
                               ("Concacaf Champions Cup", "Concachampions", "#Concachampions")):
        preset = competitions.resolve(name)
        assert (preset["name_es"], preset["tags"][0]) == (name_es, tag), name
    # The longest alias wins, and UEFA's keeps its own.
    assert competitions.resolve("UEFA Champions League")["tags"][0] != "#AFCChampionsLeague"


def _match(home="Al Fayha", away="Al Nassr", hg=1, ag=2, competition="Saudi Pro League"):
    return Match(fixture_id="alnassr-1", status="FT", home=home, away=away, home_goals=hg,
                 away_goals=ag, competition=competition, venue="Al Majmaah Sports City",
                 goals=[Goal("Cristiano Ronaldo", "Al Nassr", "30", "Normal Goal")])


def test_the_reel_says_whose_team_it_is_and_the_description_writes_it():
    assert opening_line(_match()).endswith(
        " entre el Al Fayha y el Al Nassr, el equipo de Cristiano Ronaldo, en el estadio "
        "Al Majmaah Sports City.")
    assert _summary_lead(_match()).endswith("El Al Nassr es el equipo de Cristiano Ronaldo.")
    miami = _match("Inter Miami CF", "LAFC", 2, 0, "MLS")
    assert "el Inter Miami CF, el equipo de Messi, y el LAFC" in opening_line(miami)
    assert _summary_lead(miami).endswith("El Inter Miami es el equipo de Leo Messi.")


def test_their_names_lead_the_hashtags():
    assert build_tags(_match()) == ["#Shorts", "#CristianoRonaldo", "#SaudiProLeague",
                                    "#AlNassr", "#AlFayha", "#Resumen", "#CR7"]
    miami = build_tags(_match("Inter Miami CF", "LAFC", 2, 0, "MLS"))
    assert miami[:3] == ["#Shorts", "#Messi", "#MLS"] and "#InterMiami" in miami
    # Nobody else's videos change.
    plain = build_tags(_match("Real Madrid", "Sevilla", 2, 0, "Spanish LALIGA"))
    assert "#CristianoRonaldo" not in plain and "#Messi" not in plain


def test_the_fact_check_accepts_the_star_in_his_clubs_description():
    text = ("Remontada del Al Nassr, Al Fayha 1-2 Al Nassr\n"
            + _summary_lead(_match()))
    issues = facts_check(_match(), text, ordered_score=False, summary=True)["issues"]
    assert not any("Cristiano" in i or "Ronaldo" in i for i in issues)


def test_a_match_before_the_channel_followed_the_club_is_not_in_the_feed():
    """Al Nassr's match of 12 December stays out; the one of the 16th is in."""
    saudi = Leg("alnassr", None, competitions.CRISTIANO, since="2026-12-16")
    old = Match(fixture_id=1, status="FT", home="Al Nassr", away="Al Shabab",
                home_goals=2, away_goals=0, date="2026-12-12")
    new = Match(fixture_id=2, status="FT", home="Al Fayha", away="Al Nassr",
                home_goals=2, away_goals=4, date="2026-12-16")
    assert not saudi.wants(old) and saudi.wants(new) and saudi.wants_own_video(new)
