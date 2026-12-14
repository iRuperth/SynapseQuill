"""Reading Rōnin FC's matches from roninfc.digital, as rebuilt in December 2026.

The site stopped embedding the season as JSON and moved every match to a page of
its own. Read the old way it yielded nothing at all, and nobody noticed until two
wins went unfilmed: PD Pajaril 0-4 Rōnin FC on 28 November and Rōnin FC 10-0 San
Lorenzo on 13 December. Every failure here is just as silent — a match never
noticed, a goal credited to the wrong side, a scorer dropped — so the pages
below keep the real markup the parser depends on: a schema.org SportsEvent and
the result card, with one "goles" list per column.
"""

import json
from datetime import date
from types import SimpleNamespace

import pytest

from core import competitions
from pipeline.data_sources import ronin_digital as rd
from pipeline.data_sources.ronin_digital import LayoutChanged, RoninDigitalSource, parse_match


def page(home, away, *, score="", shootout="", home_goals="", away_goals="",
         state="Finalizado", code="2027106935", competition="Tercera Catalana",
         jornada="12", ronda="", start="2026-12-13T12:30:00+01:00", location=None):
    """A match page cut down to what the parser reads, in the site's markup."""
    event = {"@context": "https://schema.org", "@type": "SportsEvent",
             "name": f"{home} {score} {away}" if score else f"{home} vs {away}",
             "startDate": start,
             "homeTeam": {"@type": "SportsTeam", "name": home, "logo": "https://cdn/h.png"},
             "awayTeam": {"@type": "SportsTeam", "name": away, "logo": "https://cdn/a.png"},
             "superEvent": {"@type": "SportsEvent", "name": competition}}
    if location:
        event["location"] = location

    def side(cls, order, goals):
        listed = f'<div class="goles">{goals}</div>' if goals else ""
        return (f'<div class="lado {cls}" style="order:{order}"><img alt=""/>'
                f'<div class="nom">x<!-- --> <br/>y</div>{listed}</div>')

    small = f"<small>{shootout}<!-- --> <!-- -->en penaltis</small>" if shootout else ""
    head = (f'<h1 class="m"><span class="sr-only">{home}<!-- --> </span>{score}'
            f'<span class="sr-only"> <!-- -->{away}</span>{small}</h1>') if score else ""
    rnd = (f"<div>Jornada<b>{jornada}<!-- --> de 30</b></div>" if jornada else
           f"<div>Ronda<b>{ronda}</b></div>")
    state_html = f'<div class="t op">Estado<b>{state}</b></div>' if state else ""
    return (f'<html><body><script type="application/ld+json">'
            f'{json.dumps(event, ensure_ascii=False)}</script>'
            f'<article class="rd-entrada res" aria-label="Resultado"><div class="cuerpo">'
            f'{side("", 1, home_goals)}{side("der", 3, away_goals)}'
            f'<div class="centro" style="order:2">{head}</div>'
            f'<div class="pie" style="order:4"><div>Competición<b>{competition}</b></div>'
            f'{rnd}</div></div><div class="talon">{state_html}'
            f'<div class="rd-codigo" aria-hidden="true"><i></i><span>{code}</span></div>'
            f'</div></article></body></html>')


def upcoming(home, away, *, start="2026-12-19T17:00:00+01:00"):
    """The page of a match not played yet: no result, no number, no state."""
    event = {"@type": "SportsEvent", "name": f"{home} vs {away}", "startDate": start,
             "homeTeam": {"name": home}, "awayTeam": {"name": away},
             "superEvent": {"name": "Tercera Catalana"}}
    return (f'<script type="application/ld+json">{json.dumps(event)}</script>'
            f'<article class="rd-entrada" aria-label="Próximo partido"><div class="cuerpo">'
            f'<div class="pie" style="order:4"><div>Competición<b>Tercera Catalana · J13</b>'
            f'</div></div></div><div class="talon"><div class="rd-codigo" aria-hidden="true">'
            f'<i></i><span>RFC·<!-- -->1912</span></div></div></article>')


SAN_LORENZO = page("Rōnin FC", "San Lorenzo", score="10-0",
                   home_goals="G. Nolla 12&#x27;, 24&#x27;, 39&#x27; · M. Pelaz 27&#x27; · "
                              "Josimar Quintero 30&#x27; · R. Carbó 36&#x27; · "
                              "S. Louah 52&#x27;, 68&#x27;, 71&#x27; · N. Louah 74&#x27;")


def _side(m, team):
    return [(g.player, g.minute) for g in m.goals if g.team == team]


def test_every_goal_is_read_with_its_scorer_and_minute():
    m = parse_match("san-lorenzo-2026-12-13", SAN_LORENZO)
    assert m.is_finished and (m.home_goals, m.away_goals) == (10, 0)
    assert len(m.goals) == 10
    assert [mn for who, mn in _side(m, "Rōnin FC") if who == "G. Nolla"] == ["12", "24", "39"]
    assert [g.minute for g in m.goals] == sorted((g.minute for g in m.goals), key=int)


def test_each_goal_belongs_to_the_column_it_sits_in():
    """The row names no club: the column is the only thing saying whose goal it
    is, home on the left ("lado"), away on the right ("lado der")."""
    m = parse_match("pa-blaugrana-sant-cugat-2026-11-21", page(
        "Pª Blaugrana Sant Cugat", "Rōnin FC", score="2-5",
        home_goals="G. Chaques 2&#x27; · M. Badia 87&#x27;",
        away_goals="N. Louah 37&#x27; · M. Pelaz 39&#x27;, 75&#x27; · Pol Rueda 46&#x27; · "
                   "A. Recort 89&#x27;"))
    assert _side(m, "Pª Blaugrana Sant Cugat") == [("G. Chaques", "2"), ("M. Badia", "87")]
    assert len(_side(m, "Rōnin FC")) == 5


def test_a_scoresheet_with_one_column_is_that_sides():
    """Can Rull RT 0-1 Rōnin FC lists a single scorer — under the AWAY column."""
    m = parse_match("can-rull-rt-2026-10-25", page(
        "Can Rull RT", "Rōnin FC", score="0-1", away_goals="M. Pelaz 32&#x27;"))
    assert [(g.player, g.team) for g in m.goals] == [("M. Pelaz", "Rōnin FC")]


def test_a_penalty_is_marked_as_one():
    m = parse_match("tibidabo-torre-romeu-b-2026-11-11", page(
        "Rōnin FC", "Tibidabo Torre Romeu B", score="1-1",
        home_goals="N. Louah 5&#x27;", away_goals="I. Parra 67&#x27; pen."))
    assert [(g.player, g.kind) for g in m.goals] == [("N. Louah", "Normal Goal"),
                                                     ("I. Parra", "Penalty")]


def test_the_id_is_the_number_videos_filmed_before_the_rebuild_carry():
    """CP San Cristóbal was filmed as "ronindigital-match-2027258799" from the old
    JSON; the rebuilt page prints the same number, so it is the same match."""
    m = parse_match("cp-san-cristobal-2026-11-04", page(
        "Rōnin FC", "CP San Cristóbal", score="2-2", shootout="3-5", code="2027258799",
        competition="Copa Catalunya", jornada="", ronda="1/32"))
    assert m.fixture_id == "match-2027258799"


def test_the_competition_lands_on_its_preset():
    league = parse_match("san-lorenzo-2026-12-13", SAN_LORENZO)
    cup = parse_match("cp-san-cristobal-2026-11-04", page(
        "Rōnin FC", "CP San Cristóbal", score="2-2", shootout="3-5",
        competition="Copa Catalunya", jornada="", ronda="1/32"))
    assert league.competition == "Tercera Catalana. Jornada 12"
    assert competitions.key_for(league.competition) == "tercera_catalana"
    assert competitions.key_for(cup.competition) == "copa_catalunya"


def test_only_an_addressed_ground_is_taken_as_the_venue():
    """The site gives Rōnin's own ground with its address, and an away fixture a
    made-up "Campo del <rival>" with none. With no venue at all the narrator put
    the 10-0 in Rubí inside the "Cívitas Metropolitano"."""
    home = parse_match("san-lorenzo-2026-12-13", page(
        "Rōnin FC", "San Lorenzo", score="1-0", home_goals="G. Nolla 12&#x27;",
        location={"@type": "Place", "name": "Campo Municipal 25 de Septiembre",
                  "address": {"@type": "PostalAddress", "addressLocality": "Rubí"}}))
    away = parse_match("pd-pajaril-2026-11-28", page(
        "PD Pajaril", "Rōnin FC", score="0-1", away_goals="D. Ares 16&#x27;",
        location={"@type": "Place", "name": "Campo del PD Pajaril"}))
    assert (home.venue, home.city) == ("Campo Municipal 25 de Septiembre", "Rubí")
    assert away.venue == "" and away.city == ""


def test_an_upcoming_match_has_no_score_and_its_link_for_an_id():
    m = parse_match("badia-del-valles-2026-12-19", upcoming("Badia del Vallès", "Rōnin FC"))
    assert not m.is_finished
    assert m.home_goals is None and m.goals == []
    assert m.fixture_id == "badia-del-valles-2026-12-19"
    assert m.competition == "Tercera Catalana. Jornada 13"


def test_a_match_not_finished_yet_names_no_scorer():
    """A live page lists the goals so far; filmed from that, a reel would
    narrate a half-played match as a result."""
    m = parse_match("san-lorenzo-2026-12-13", page(
        "Rōnin FC", "San Lorenzo", score="3-0", state="En directo",
        home_goals="G. Nolla 12&#x27;, 24&#x27;, 39&#x27;"))
    assert not m.is_finished and m.goals == [] and m.home_goals is None


# ── the source, with the site and the cache stood in for ─────────────────
class _Cache:
    def __init__(self):
        self.store = {}

    def get(self, parts, max_age=None):
        return self.store.get(parts)

    def get_stale(self, parts):
        return self.store.get(parts)

    def put(self, parts, data):
        self.store[parts] = data


CALENDAR = ('<a class="usado liga" href="/partidos/pd-pajaril-2026-11-28">J11</a>'
            '<a class="usado liga" href="/partidos/san-lorenzo-2026-12-13">J12</a>'
            '<a class="rd-tal liga" href="/partidos/badia-del-valles-2026-12-19">J13</a>'
            '<a href="/partidos/san-lorenzo-2026-12-13/story?descargar">story</a>')
PAJARIL = page("PD Pajaril", "Rōnin FC", score="0-4", code="2027106926", jornada="11",
               start="2026-11-28T20:00:00+01:00",
               away_goals="D. Ares 16&#x27; · D. Soriano 22&#x27; · S. Louah 46&#x27; · "
                          "M. Pelaz 63&#x27;")


@pytest.fixture
def site(monkeypatch):
    pages = {"/partidos": CALENDAR, "/partidos/pd-pajaril-2026-11-28": PAJARIL,
             "/partidos/san-lorenzo-2026-12-13": SAN_LORENZO,
             "/partidos/badia-del-valles-2026-12-19": upcoming("Badia del Vallès", "Rōnin FC")}
    hits = []

    def get(url, headers=None, timeout=None):
        path = url.removeprefix(rd._BASE)
        hits.append(path)
        return SimpleNamespace(ok=path in pages, text=pages.get(path, ""),
                               raise_for_status=lambda: None)

    class _Today(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 14)

    monkeypatch.setattr(rd, "cache", _Cache())
    monkeypatch.setattr(rd.requests, "get", get)
    monkeypatch.setattr(rd, "_date", _Today)
    return SimpleNamespace(pages=pages, hits=hits)


def test_the_days_match_comes_from_its_page(site):
    got = RoninDigitalSource().fixtures_on("2026-12-13")
    assert [(m.fixture_id, m.home_goals, m.away_goals, len(m.goals)) for m in got] == \
        [("match-2027106935", 10, 0, 10)]


def test_the_latest_results_skip_the_match_still_to_play(site):
    got = RoninDigitalSource().latest_finished(5)
    assert [m.fixture_id for m in got] == ["match-2027106935", "match-2027106926"]


def test_a_played_match_is_found_by_its_number(site):
    m = RoninDigitalSource().fixture("match-2027106926")
    assert (m.home, m.home_goals, m.away_goals) == ("PD Pajaril", 0, 4)


def test_a_played_matchs_page_is_fetched_once(site):
    source = RoninDigitalSource()
    source.fixtures_on("2026-12-13")
    source.fixture("match-2027106935")
    assert site.hits.count("/partidos/san-lorenzo-2026-12-13") == 1


def test_a_calendar_linking_to_no_match_raises_instead_of_going_quiet(site):
    """Returning nothing is what let the rebuild go unnoticed: the fallback took
    an empty list for a quiet month."""
    site.pages["/partidos"] = "<html>Nada por aquí</html>"
    with pytest.raises(LayoutChanged):
        RoninDigitalSource().fixtures_on("2026-12-13")
