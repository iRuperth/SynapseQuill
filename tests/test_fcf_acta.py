"""Reading Rōnin FC's league matches from roninfc.fans, the source that names
the scorers.

Every failure here is SILENT — nothing raises, the video just goes out poorer:

  · the listing matching nothing   -> FallbackSource hands the season to the
                                      backup, which carries only the score. This
                                      is what happened from September 2026 on,
                                      after the site was rebuilt: every Rōnin
                                      video narrated a bare scoreline
  · a goal read from the wrong side -> the narration credits the opponent
  · a result filmed before its acta -> the same bare scoreline, one match at a
                                       time, because the site syncs results and
                                       match reports separately

The fixtures below are cut down from the real pages but keep the structure the
parser depends on: the month's games as JSON inside the Next.js payload, and
the "Cronología" as rows of [home column | minute | away column].
"""

import json
from datetime import datetime, timezone

import pytest

from core import competitions
from pipeline.data_sources import fcf
from pipeline.data_sources.fallback import FallbackSource
from pipeline.data_sources.fcf import FcfSource, LayoutChanged, id_to_path, slug_to_id
from tests.test_ronin_fallback import _Fake, _m

SLUG = "/competicio/acta/4116936"
FID = slug_to_id(SLUG)


# ── page builders ────────────────────────────────────────────────────────
def _listing(month: str, games: list[dict]) -> str:
    """A results page as the site renders it: the props inside RSC chunks."""
    props = {"initialMonth": month, "initialMonthGames": games, "initialFilter": "all"}
    compact = json.dumps(props, ensure_ascii=False, separators=(",", ":"))
    chunk = json.dumps("26:" + compact)[1:-1]
    return (f'<html><body><h3>{month}</h3>'
            f'<script>self.__next_f.push([1,"{chunk}"])</script></body></html>')


def _game(slug=SLUG, home="Pª BLAUGRANA RAMON LLORENS A", away="RÖNIN FUTBOL CLUB A",
          hg=0, ag=5, when="2026-10-10T16:00:00+00:00", status="finished") -> dict:
    return {"local_name": home, "local_logo": "https://files.fcf.cat/escudos/h.png",
            "local_goals": hg, "away_name": away,
            "away_logo": "https://www.roninfc.fans/ronin.png", "away_goals": ag,
            "datetime": when, "stadium": "CAMP DE FUTBOL ZEM CAN ROSÉS (2)",
            "slug": slug, "video": None, "status": status}


def _cell(event, align):
    if not event:
        return '<div class="flex items-center justify-end gap-2 min-w-0"></div>'
    name, label = event
    who = f'<div class="truncate text-white font-semibold">{name}</div>' if name else ""
    icon = '<svg viewBox="0 0 24 24"><path d="M12 2C6.48 2 2 6.48 2 12"></path></svg>'
    body = (f'<div class="min-w-0 text-{align}">{who}'
            f'<div class="text-xs uppercase tracking-widest">{label}</div></div>')
    # The home column puts the icon after the text, the away column before it.
    inner = body + icon if align == "right" else icon + body
    return f'<div class="flex items-center gap-2 min-w-0">{inner}</div>'


def _row(minute, home=None, away=None) -> str:
    return (f'<li data-reveal="true" class="relative grid">{_cell(home, "right")}'
            f'<div class="relative z-10 w-12">{minute}<!-- -->&#x27;</div>'
            f'{_cell(away, "left")}</li>')


def _acta(rows, title="Pª BLAUGRANA RAMON LLORENS A 0-5 RÖNIN FUTBOL CLUB A",
          closed=True, when=("10/10/2026", "18:00")) -> str:
    state = "Acta cerrada" if closed else "Acta abierta"
    return f"""<html><head><title>Acta: {title} | Rönin FC Supporters</title></head><body>
<span class="clip-angle-sm"><span class="size-2 rounded-full"></span>{state}</span>
<span><svg><path d="M0 0"></path></svg> <!-- -->{when[0]}</span><span> <!-- -->{when[1]}</span>
<div class="clip-angle bg-panel"><h3 class="text-2xl">Cronología</h3>
<ol class="relative"><div class="absolute left-1/2"></div>{"".join(rows)}</ol></div>
</body></html>"""


ACTA_0_5 = _acta([
    _row(36, away=("PLANAS ANTOLINEZ, CARLES", "Gol")),
    _row(55, away=("GOMEZ PEREIRA, GERARD", "Amarilla")),
    _row(63, away=("ALVARO SALOMON, EDGAR", "Gol")),
    _row(76, home=("COMAS AVALOS, MARC", "Amarilla")),
    _row(80, away=("NOLLA I SALVANS, GERARD", "Gol")),
    _row(84, away=("NOLLA I SALVANS, GERARD", "Gol")),
    _row(89, away=("PELAZ RUIZ, MARC", "Gol")),
])

STANDINGS = ('<html><body><span aria-hidden="true">Liga</span><div><span>3ª Catalana'
             '</span></div><h1><span>Clasificación</span></h1></body></html>')


def _source(pages: dict[str, str]) -> FcfSource:
    """A source whose every request is answered from `pages` (path -> HTML).

    The base URL is one no real cache entry was ever written under, so the
    on-disk cache misses and every read goes through the stub."""
    class _Cfg:
        FCF_BASE_URL = "https://fcf.invalid"

    src = FcfSource(_Cfg())
    src._get = lambda path, ttl: pages[path]
    return src


def _pages(listing=None, acta=ACTA_0_5) -> dict[str, str]:
    return {
        "/resultados/partidos?temporada=2026&mes=2026-10":
            listing if listing is not None else _listing("2026-10", [_game()]),
        id_to_path(FID): acta,
        "/resultados/clasificacion": STANDINGS,
    }


# ── the listing ──────────────────────────────────────────────────────────
def test_the_listing_is_read_from_the_embedded_json():
    [m] = _source(_pages()).fixtures_on("2026-10-10")
    assert m.is_finished
    assert (m.home, m.away) == ("Peña Blaugrana Ramon Llorens", "Rōnin FC")
    assert (m.home_goals, m.away_goals) == (0, 5)
    assert m.venue == "CAMP DE FUTBOL ZEM CAN ROSÉS (2)"
    assert m.home_logo and m.away_logo           # the backup had crests; so must this
    assert m.kickoff == "2026-10-10T16:00:00+00:00"


def test_the_league_is_named_from_the_standings_and_lands_on_its_preset():
    """2026/27 acta links carry no competition. Unnamed, a Rōnin video would be
    tagged #Futbol and titled without its division."""
    [m] = _source(_pages()).fixtures_on("2026-10-10")
    assert m.competition == "3ª Catalana"
    assert competitions.key_for(m.competition) == "tercera_catalana"


def test_the_day_is_the_clubs_own_not_utc():
    """FallbackSource pairs the two Rōnin sources by DAY, and the backup dates in
    local time. A 00:30 kickoff is 22:30Z the day before: dated in UTC it would
    not pair, and the same match would be filmed twice."""
    late = _game(when="2026-10-10T22:30:00+00:00")
    [m] = _source(_pages(listing=_listing("2026-10", [late]))).fixtures_on("2026-10-11")
    assert m.date == "2026-10-11"


def test_a_month_the_site_substitutes_is_not_reported_as_the_one_asked_for():
    """Asked for a month with no games, the site serves the current month
    instead. Taken at face value, October's matches would be returned as
    August's."""
    pages = _pages()
    pages["/resultados/partidos?temporada=2026&mes=2026-08"] = _listing("2026-10", [_game()])
    assert _source(pages).fixtures_on("2026-08-15") == []


def test_a_listing_without_the_match_data_raises_instead_of_returning_nothing():
    """The bug this file exists for: the old parser met the rebuilt site, found
    nothing, and said so by returning [] — which FallbackSource cannot tell from
    a month with no games."""
    src = _source(_pages(listing="<html><body>Partidos</body></html>"))
    with pytest.raises(LayoutChanged):
        src.fixtures_on("2026-10-10")


def test_a_rebuilt_listing_puts_the_backup_in_charge_loudly(capsys):
    src = _source(_pages(listing="<html><body>Partidos</body></html>"))
    feed = FallbackSource(src, _Fake("ronindigital", [_m("match-1", day="2026-10-10")]))
    assert [str(m.fixture_id) for m in feed.fixtures_on("2026-10-10")] == \
        ["ronindigital-match-1"]
    assert "'fcf' failed" in capsys.readouterr().out


# ── the acta ─────────────────────────────────────────────────────────────
def test_goals_and_cards_are_credited_by_the_column_they_sit_in():
    m = _source(_pages()).fixture(FID)
    assert [(g.minute, g.player, g.team) for g in m.goals] == [
        ("36", "Carles Planas Antolinez", "Rōnin FC"),
        ("63", "Edgar Alvaro Salomon", "Rōnin FC"),
        ("80", "Gerard Nolla i Salvans", "Rōnin FC"),
        ("84", "Gerard Nolla i Salvans", "Rōnin FC"),
        ("89", "Marc Pelaz Ruiz", "Rōnin FC"),
    ]
    assert [(c.minute, c.player, c.team, c.color) for c in m.cards] == [
        ("55", "Gerard Gomez Pereira", "Rōnin FC", "Yellow"),
        ("76", "Marc Comas Avalos", "Peña Blaugrana Ramon Llorens", "Yellow"),
    ]


def test_an_own_goal_counts_for_the_side_whose_column_it_is_in():
    """The acta puts an own goal in the column of the side that GAINED it, with
    the opponent's name on it — Rōnin 9-0 Vallirana B, 2025/26, minute 14."""
    acta = _acta([_row(14, home=("MOLINER SANTOS, DAVID", "Gol en propia"))],
                 title="RÖNIN FUTBOL CLUB A 1-0 VALLIRANA C.F. B")
    game = _game(home="RÖNIN FUTBOL CLUB A", away="VALLIRANA C.F. B", hg=1, ag=0)
    m = _source(_pages(listing=_listing("2026-10", [game]), acta=acta)).fixture(FID)
    [g] = m.goals
    assert (g.team, g.kind, g.player) == ("Rōnin FC", "Own Goal", "David Moliner Santos")


def test_a_booking_with_no_name_is_the_benchs_and_is_left_out():
    """Castellbisbal 1-2 Rōnin, minute 76: a yellow with no player on it. The
    narrator would otherwise read out a card 'for  of Castellbisbal'."""
    acta = _acta([_row(76, home=("", "Amarilla")),
                  _row(80, home=("ELIAS RUIZ, MARC", "Roja"))])
    m = _source(_pages(acta=acta)).fixture(FID)
    assert [(c.player, c.color) for c in m.cards] == [("Marc Elias Ruiz", "Red")]


def test_a_surname_that_starts_like_a_label_is_still_a_name():
    acta = _acta([_row(10, away=("GOLOBART PUIG, JAN", "Gol"))])
    [g] = _source(_pages(acta=acta)).fixture(FID).goals
    assert g.player == "Jan Golobart Puig"


def test_the_acta_alone_is_enough_when_the_listing_does_not_have_the_match():
    """`--match` on an old id, or a listing that moved on: the acta's own header
    still names both sides, the score and the day."""
    pages = _pages(listing=_listing("2026-10", []))
    m = _source(pages).fixture(FID)
    assert m.scoreline == "Peña Blaugrana Ramon Llorens 0-5 Rōnin FC"
    assert m.date == "2026-10-10"
    assert m.kickoff == "2026-10-10T16:00:00+00:00"
    assert len(m.goals) == 5


# ── waiting for the acta ─────────────────────────────────────────────────
def _at(hour: int, day: int = 10):
    return lambda: datetime(2026, 10, day, hour, tzinfo=timezone.utc)


def test_a_result_listed_before_its_acta_fills_in_is_not_finished_yet(monkeypatch):
    """Filmed now, it would narrate the bare scoreline the acta exists to avoid."""
    monkeypatch.setattr(fcf, "_now", _at(19))
    open_acta = _acta([_row(36, away=("PLANAS ANTOLINEZ, CARLES", "Gol"))], closed=False)
    [m] = _source(_pages(acta=open_acta)).fixtures_on("2026-10-10")
    assert not m.is_finished


def test_it_is_finished_as_soon_as_the_acta_accounts_for_every_goal(monkeypatch):
    """Even before the referee closes it: five goals listed, five in the acta."""
    monkeypatch.setattr(fcf, "_now", _at(19))
    complete_but_open = ACTA_0_5.replace("Acta cerrada", "Acta abierta")
    [m] = _source(_pages(acta=complete_but_open)).fixtures_on("2026-10-10")
    assert m.is_finished


def test_the_wait_ends_while_the_scheduler_can_still_see_the_match(monkeypatch):
    """An acta that never fills in must cost the goals, not the video: the
    scheduler only looks at yesterday and today."""
    monkeypatch.setattr(fcf, "_now", _at(5, day=11))     # 13 h after kickoff
    open_acta = _acta([], closed=False)
    [m] = _source(_pages(acta=open_acta)).fixtures_on("2026-10-10")
    assert m.is_finished


def test_a_day_waiting_for_its_acta_is_still_held_back_from_the_backup(monkeypatch):
    """The acta is worth the wait; the backup jumping in would publish the
    poorer video first and block the richer one for good."""
    monkeypatch.setattr(fcf, "_now", _at(19))
    src = _source(_pages(acta=_acta([], closed=False)))
    feed = FallbackSource(src, _Fake("ronindigital", [_m("match-1", day="2026-10-10")]))
    got = feed.fixtures_on("2026-10-10")
    assert [str(m.fixture_id) for m in got] == [FID]
    assert not got[0].is_finished


# ── ids and names ────────────────────────────────────────────────────────
@pytest.mark.parametrize("slug, competition", [
    ("/competicio/acta/4116936", "3ª Catalana"),
    ("/acta/2526/futbol-11/quarta-catalana/grup-25/4cat/ronin-futbol-club-a/4cat/"
     "pa-recsan-feliu-llobregat-a", "Quarta Catalana"),
    ("/acta/2526/amistosos/2", "Amistoso"),
])
def test_ids_round_trip_and_name_their_competition(slug, competition):
    fid = slug_to_id(slug)
    assert "/" not in fid
    assert id_to_path(fid) == "/resultados/partidos" + slug
    assert _source(_pages())._competition(slug) == competition


def test_a_club_type_in_front_does_not_lower_the_name_after_it():
    assert fcf._club("LA ROMANICA, C.F. A") == "C.F. La Romanica"
    assert fcf._club("CAN RULL ROMULO TRONCHONI, CFU A") == "CFU Can Rull Romulo Tronchoni"
    assert fcf._club("ESCOLA DE FUTBOL VILADECAVALLS, C. A") == \
        "C. Escola de Futbol Viladecavalls"


# ── the elevens ──────────────────────────────────────────────────────────
def _squad(title, players) -> str:
    rows = "".join(
        f'<div class="group flex"><div class="flex"><span class="w-9">{n}</span>'
        f'<span class="truncate">{name}</span></div><div class="shrink-0"><span title="13&#x27;">'
        f'13<!-- -->&#x27;</span></div></div>' for n, name in players)
    return f'<div class="px-4">{title}</div><div>{rows}</div>'


def _side(where, team, starters, bench) -> str:
    staff = '<div class="px-4">Cuerpo técnico</div><div><div><span>RUIZ, R</span>' \
            '<span>DELEGAT</span></div></div>'
    return (f'<div class="clip-angle"><div><div>{where}</div><h3>{team}</h3></div>'
            f'{_squad("Titulares", starters)}{_squad("Suplentes", bench)}{staff}</div>')


HOME_XI = [(n, f"LOCAL {n}, JUAN") for n in range(1, 12)]
AWAY_XI = [(10, "COLL SOLER, OSCAR"), (25, "PEREZ AGUDO, DANIEL"), (21, "SORIANO GOMEZ, DAVID"),
           *[(n, f"VISITANTE {n}, PAU") for n in range(2, 10)]]


def _with_elevens(home=HOME_XI, away=AWAY_XI) -> str:
    block = ('<div class="grid">' + _side("Local", "PB", home, [(12, "BANCO, LUIS")])
             + _side("Visitante", "RÖNIN", away, [(31, "RODRIGUEZ JAIMEZ, VICTOR")]) + "</div>")
    return ACTA_0_5.replace("</body>", block + "</body>")


def test_both_elevens_and_benches_are_read_from_the_acta():
    m = _source(_pages(acta=_with_elevens())).fixture(FID)
    away = m.away_lineup
    assert len(m.home_lineup.players) == len(away.players) == 11
    assert [(p.number, p.name) for p in away.bench] == [("31", "Victor Rodriguez Jaimez")]
    soriano = next(p for p in away.players if p.number == "21")
    assert (soriano.name, soriano.label) == ("David Soriano Gomez", "Soriano")
    # The staff come after under their own heading and are nobody's players.
    assert not any("Ruiz" in p.name for p in [*m.home_lineup.players, *m.home_lineup.bench])


def test_an_incomplete_eleven_is_not_drawn():
    m = _source(_pages(acta=_with_elevens(away=AWAY_XI[:10]))).fixture(FID)
    assert m.home_lineup is not None and m.away_lineup is None


def test_an_acta_without_elevens_is_still_a_match():
    m = _source(_pages()).fixture(FID)
    assert m.home_lineup is None and len(m.goals) == 5
