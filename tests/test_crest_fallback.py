"""A club ESPN sends without a crest gets one from TheSportsDB, and never the
wrong one.

Zamora CF 0-3 Real Betis went out with "ZAM" in a circle: ESPN has no crest for
Zamora CF, nor for 75 other small clubs of the Copa del Rey in the match cache.
"""

import pytest

from pipeline.data_sources import cache, crests
from pipeline.data_sources.espn import _crest

ZAMORA = {"strTeam": "Zamora", "strTeamAlternate": "Zamora CF", "strSport": "Soccer",
          "strCountry": "Spain", "strBadge": "https://r2.thesportsdb.com/zamora.png"}


def _team(name, alt="", country="Spain", badge=None):
    return {"strTeam": name, "strTeamAlternate": alt, "strSport": "Soccer",
            "strCountry": country, "strBadge": badge or f"https://tsdb/{name}.png"}


@pytest.fixture
def searches(monkeypatch, tmp_path):
    """TheSportsDB answering from a dict of query → clubs, with a clean cache."""
    monkeypatch.setattr(cache, "_CACHE_DIR", tmp_path)
    asked = []

    def install(answers):
        def fake(name, key):
            asked.append(name)
            return answers.get(name, [])
        monkeypatch.setattr(crests, "_search", fake)
        return asked
    return install


def test_espn_crest_is_kept_and_nothing_is_looked_up(searches):
    asked = searches({})
    betis = {"team": {"displayName": "Real Betis",
                      "logos": [{"href": "https://a.espncdn.com/i/teamlogos/soccer/500/244.png"}]}}
    assert _crest(betis, "esp.copa_del_rey").endswith("/244.png")
    assert asked == []


def test_a_bare_club_gets_its_crest_by_name_without_its_club_type(searches):
    asked = searches({"Zamora": [ZAMORA]})
    zamora = {"team": {"displayName": "Zamora CF"}}   # no logos, no logo
    assert _crest(zamora, "esp.copa_del_rey") == ZAMORA["strBadge"]
    assert asked == ["Zamora CF", "Zamora"]


def test_the_answer_is_kept_so_the_next_render_asks_nothing(searches):
    asked = searches({"Zamora": [ZAMORA]})
    crests.crest_for("Zamora CF", "esp.copa_del_rey")
    asked.clear()
    assert crests.crest_for("Zamora CF", "esp.copa_del_rey") == ZAMORA["strBadge"]
    assert asked == []


def test_no_answer_is_not_remembered_as_no_crest(searches, monkeypatch):
    searches({})
    monkeypatch.setattr(crests, "_search", lambda name, key: None)   # 429 / offline
    assert crests.crest_for("Zamora CF", "esp.copa_del_rey") == ""
    asked = searches({"Zamora": [ZAMORA]})
    assert crests.crest_for("Zamora CF", "esp.copa_del_rey") == ZAMORA["strBadge"]
    assert asked


def test_a_club_from_another_country_or_sport_is_not_taken(searches):
    searches({"Alcalá": [_team("Alcalá", country="Portugal"),
                         {**_team("Alcalá"), "strSport": "Basketball"}]})
    assert crests.crest_for("Alcalá", "esp.copa_del_rey") == ""


def test_a_reserve_or_womens_side_is_not_the_first_team(searches):
    searches({"Coria": [_team("Coria B"), _team("Coria Femenino")]})
    assert crests.crest_for("Coria", "esp.copa_del_rey") == ""


def test_a_longer_name_is_taken_only_when_it_is_the_only_one(searches):
    searches({"Sestao": [_team("Sestao River", "Sestao River Club, Sestao")]})
    assert crests.crest_for("Sestao", "esp.copa_del_rey").endswith("Sestao River.png")
    searches({"Atlético": [_team("Atlético Madrid"), _team("Atlético Baleares")]})
    assert crests.crest_for("Atlético", "esp.copa_del_rey") == ""


def test_accents_and_filler_words_do_not_stop_a_match(searches):
    searches({"Sporting Hortaleza": [_team("Sporting de Hortaleza")],
              "UB Lebrijana": [_team("Lebrijana", "Unión Balompédica Lebrijana")],
              "Real Jaen CF": [_team("Real Jaén")]})
    assert crests.crest_for("Sporting Hortaleza", "esp.copa_del_rey")
    assert crests.crest_for("UB Lebrijana", "esp.copa_del_rey")
    assert crests.crest_for("Real Jaen CF", "esp.copa_del_rey")


def test_a_league_with_no_known_country_is_not_looked_up(searches):
    asked = searches({"Zamora CF": [ZAMORA]})
    assert crests.crest_for("Zamora CF", "fifa.world") == ""
    assert asked == []
