"""
ronin_digital.py — Rōnin FC's fixtures and results from the club's community
site, roninfc.digital.

WHY A SECOND RŌNIN SOURCE. The primary one (fcf.py, reading roninfc.fans) is
richer by far: it republishes the federation's own acta, so it carries scorers,
minutes, cards, referee and line-ups. But on 4 Sep 2026 it held NOTHING of the
2026/27 season — no results and no calendar, its front page still reading
"Último Partido 16/05/26" and "No hay partidos próximos" — while this site and
BeSoccer both already listed the full Tercera Catalana fixture list. A club feed
that goes quiet for a whole season is not a feed, so this exists to guarantee
the match is at least NOTICED. See fallback.FallbackSource for how the two are
combined: the acta still wins whenever it has the result.

THE SITE WAS REBUILT, AND THIS WENT BLIND. Until November 2026 the fixtures page
embedded the whole season as JSON, and that JSON was what this module read. By
December the page embedded only the NEXT match, the rest of the calendar became
plain links to one page per match, and this source found no result at all — so
when roninfc.fans was slow to publish, there was nothing to fall back on, and
PD Pajaril 0-4 Rōnin FC (28 Nov) and Rōnin FC 10-0 San Lorenzo (13 Dec) got no
video. A calendar that links to no match now raises LayoutChanged, which the
fallback logs on every poll, instead of quietly returning nothing.

WHAT IT YIELDS: the score (and a shoot-out), both crests, the kickoff, the
competition and Rōnin's own ground when it is the home side — and, since the
rebuild, every goal with its scorer, its minute and its side, penalties marked,
both starting elevens with their shirt numbers, and every substitution with its
minute. The acta has the elevens too but no substitutions at all, so for those
this site is the only source (fallback.py hands them to the acta's match). It
also serves the league table, see table_after. Nothing here says when a penalty
was missed.

HOW IT IS READ.
    calendar   /partidos — every match of the season, played or not, as a link
               /partidos/<rival>-<YYYY-MM-DD>. The date in the link is the
               club's own calendar day, which is all fixtures_on needs.
    match      /partidos/<rival>-<YYYY-MM-DD> — a schema.org SportsEvent (teams,
               crests, kickoff, competition) and the result card: the score
               with any shoot-out in its <small>, one "goles" list per side
               (the column says whose goals they are: "lado" is the home side,
               "lado der" the away one), the state and the site's own match
               number. Below it, the "Minuto a minuto" list (a change is
               <li class="cambio">, who comes on in "rd-verde" and who goes off
               in "rd-rojo", in the home or the away cell) and the
               "Alineaciones" block, one column per side. A played match's page
               is final, so it is cached for a month; any other for fifteen
               minutes.
    table      /clasificacion — the league table, <table class="rd-tabla">.
robots.txt allows all of it (verified 14 Dec 2026: `User-agent: * / Allow: /`,
Content-Signal search=yes, ai-train=no — nothing here trains a model).

Fixture ids are the site's own match numbers ("match-2027106935") — the same
numbers its embedded JSON used, so matches filmed before the rebuild keep their
ids. An upcoming match carries no number yet, so until it is played its id is
its link slug.
"""

import html as _html
import json
import re
from collections import Counter
from datetime import date as _date

import requests

from pipeline.lineups import rows_by_number
from pipeline.match_monitor import Goal, Lineup, Match, Player, Sub
from pipeline.scoreline import _words

from . import cache
from .base import FootballDataSource

_BASE = "https://roninfc.digital"
_FIXTURES = "/partidos"
_STANDINGS = "/clasificacion"

# Identify ourselves honestly rather than impersonating a browser. This is a
# community site run by supporters, not a CDN-backed API.
_HEADERS = {"User-Agent": "F88tball/1.0 (football highlight generator; contact via repo)"}
_TIMEOUT = 30

# The calendar and an unplayed match's page: fifteen minutes bounds the site to
# a few requests an hour however often the scheduler wakes.
_TTL = 15 * 60
# A played match's page never changes again.
_DONE_TTL = 30 * 24 * 3600

# A finished match on this site is labelled in Spanish. Anything else is not a
# result yet.
_DONE = "finalizado"

_LINK = re.compile(r'href="/partidos/([a-z0-9-]+?-(\d{4}-\d{2}-\d{2}))"')
_LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
_CARD = re.compile(r'<article class="rd-entrada[^"]*"[^>]*>(.*?)</article>', re.S)
_SIDE = re.compile(r'<div class="lado( der)?\s*"[^>]*>(.*?)(?=<div class="lado|<div class="centro)',
                   re.S)
_GOALS = re.compile(r'<div class="goles">(.*?)</div>', re.S)
_SCORE = re.compile(r'<h1 class="m">(.*?)</h1>', re.S)
_FIELD = re.compile(r">(Estado|Jornada|Ronda|Competición)<b>(.*?)</b>", re.S)
_CHANGE = re.compile(r'<li class="cambio">(.*?)</li>', re.S)
_CHANGE_CELLS = re.compile(r'<span class="ev l">(.*?)<span class="min">(.*?)</span>(.*)', re.S)
_ON = re.compile(r'<span class="rd-verde">(.*?)</span>', re.S)
_OFF = re.compile(r'<span class="rd-rojo">(.*?)</span>', re.S)
_ELEVEN = re.compile(r'<div class="cab">.*?(?=<div class="cab">|</section>)', re.S)
_GROUP = re.compile(r"<h3>(.*?)</h3>\s*<ul>(.*?)</ul>", re.S)
_PLAYER = re.compile(r'<span class="dr">(.*?)</span>\s*<span>(.*?)</span>', re.S)
_TABLE = re.compile(r'<table class="rd-tabla">(.*?)</table>', re.S)
_LEAGUE = re.compile(r'<div class="k">([^<]*?)\s*·\s*temporada', re.I)
_CODE = re.compile(r'rd-codigo[^>]*>\s*<i></i>\s*<span>(\d+)</span>')
# One minute of a scorer's entry, with what the site marks after it: "67' pen."
# for a penalty, and "p.p." would be an own goal (none so far in 2026/27).
_MINUTE = re.compile(r"(\d+(?:\+\d+)?)\s*['’]\s*(pen\.?|p\.\s?p\.?|\(p\.?p\.?\))?", re.I)


class LayoutChanged(RuntimeError):
    """The page no longer carries what this module reads. Raised instead of
    returning nothing — see the module docstring for what the silence cost."""


def _text(fragment: str) -> str:
    """Visible text of an HTML fragment, whitespace-collapsed."""
    bare = re.sub(r"<[^>]+>", " ", fragment.replace("<!-- -->", ""))
    return re.sub(r"\s+", " ", _html.unescape(bare)).strip()


def _crest(url: str) -> str:
    """A crest at a size worth drawing. The rivals' crests come from resfu's CDN
    as 60-pixel thumbnails ("…/3829.png?size=60x"), which is what put San
    Lorenzo's crest on the 10-0 reel at a fraction of Rōnin's; the same CDN
    serves any width it is asked for."""
    if "resfu.com/" in url:
        return re.sub(r"([?&]size=)\d+x", r"\g<1>500x", url)
    return url


def _minute_key(event: Goal | Sub) -> tuple[int, int]:
    base, _, extra = event.minute.partition("+")
    return int(base), int(extra or 0)


def _goals(fragment: str, team: str) -> list[Goal]:
    """One side's scorers — "G. Nolla 12', 24', 39' · I. Parra 67' pen." — as one
    Goal per minute."""
    out = []
    for entry in _text(fragment).split("·"):
        first = re.search(r"\d", entry)
        if first is None:
            continue
        player = entry[:first.start()].strip(" ,")
        for minute, mark in _MINUTE.findall(entry[first.start():]):
            mark = mark.lower()
            kind = ("Penalty" if mark.startswith("pen") else
                    "Own Goal" if mark else "Normal Goal")
            out.append(Goal(player=player, team=team, minute=minute, kind=kind))
    return out


def _scores(card: str) -> tuple:
    """(home, away, home_pens, away_pens) from the result card's headline:
    "2-2" with "3-5 en penaltis" in its <small>. A score it cannot read stays
    unknown rather than guessed."""
    h1 = _SCORE.search(card)
    if h1 is None:
        return None, None, None, None
    head = re.sub(r'<span class="sr-only">.*?</span>', " ", h1.group(1), flags=re.S)
    small = re.search(r"<small>(.*?)</small>", head, re.S)
    main = re.fullmatch(r"(\d+)\s*-\s*(\d+)", _text(re.sub(r"<small>.*?</small>", " ", head,
                                                            flags=re.S)))
    if main is None:
        return None, None, None, None
    pens = re.search(r"(\d+)\s*-\s*(\d+)\s*en penaltis", _text(small.group(1))) if small else None
    return (int(main.group(1)), int(main.group(2)),
            int(pens.group(1)) if pens else None, int(pens.group(2)) if pens else None)


def _changes(page: str, home: str, away: str) -> list[Sub]:
    """The substitutions of the "Minuto a minuto" list. The cell a change sits
    in — left of the minute or right of it — is what says whose it is."""
    out = []
    for row in _CHANGE.findall(page):
        cells = _CHANGE_CELLS.search(row)
        if cells is None:
            continue
        minute = re.sub(r"[^\d+]", "", _text(cells.group(2)))
        for cell, team in ((cells.group(1), home), (cells.group(3), away)):
            on, off = _ON.search(cell), _OFF.search(cell)
            if on and off and minute:
                out.append(Sub(on=_text(on.group(1)), off=_text(off.group(1)),
                               team=team, minute=minute))
    return out


def _right_way_round(subs: list[Sub], lineup: Lineup | None) -> list[Sub]:
    """One side's changes with whoever comes ON coming off the bench.

    The site has them backwards on some pages: for Rōnin FC 4-1 Olimpic Can
    Fatjo B every change of both sides brings a starter "on" for a substitute it
    marks as not having played. The elevens on the same page settle it, change by
    change; one that fits neither way round (a name the sheet does not carry) is
    dropped rather than told wrong."""
    if lineup is None:
        return subs
    pitch = Counter(p.name for p in lineup.players)
    bench = Counter(p.name for p in lineup.bench)
    out = []
    for s in subs:
        if not (pitch[s.off] and bench[s.on]):
            if not (pitch[s.on] and bench[s.off]):
                continue
            s.on, s.off = s.off, s.on
        pitch[s.off] -= 1
        bench[s.on] -= 1
        pitch[s.on] += 1
        bench[s.off] += 1          # the lower tiers let a player come back on
        out.append(s)
    return out


def _elevens(page: str, home: str, away: str) -> tuple[Lineup | None, Lineup | None]:
    """Both starting elevens, the home column first. Rōnin's own players come
    under their squad position, a rival's all under "Once inicial"; neither is a
    formation, so none is set (see lineups.py)."""
    at = page.find('<div class="rd-alin">')
    if at < 0:
        return None, None
    sides: list[Lineup | None] = []
    for team, column in zip((home, away), _ELEVEN.findall(page[at:]), strict=False):
        starters, bench = [], []
        for heading, listed in _GROUP.findall(column):
            group = _text(heading)
            for number, who in _PLAYER.findall(listed):
                name = re.sub(r"\s*\(no jugó\)\s*$", "", _text(who))
                if not name:
                    continue
                player = Player(name=name, label=name, number=_text(number))
                if group.lower().startswith("suplente"):
                    bench.append(player)
                else:
                    if not group.lower().startswith("once"):
                        player.position = group
                    starters.append(player)
        sides.append(Lineup(team=team, rows=rows_by_number(starters), bench=bench)
                     if len(starters) == 11 else None)
    sides += [None] * (2 - len(sides))
    return sides[0], sides[1]


def parse_match(slug: str, page: str) -> Match | None:
    """A match page as a Match, or None when it is not one."""
    event = None
    for raw in _LD.findall(page):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("@type") == "SportsEvent":
            event = data
    card = _CARD.search(page)
    if event is None or card is None:
        return None
    card = card.group(1)
    home_team, away_team = event.get("homeTeam") or {}, event.get("awayTeam") or {}
    home = (home_team.get("name") or "").strip()
    away = (away_team.get("name") or "").strip()
    if not home or not away:
        return None
    fields = {k: _text(v) for k, v in _FIELD.findall(card)}
    finished = fields.get("Estado", "").lower() == _DONE

    competition = ((event.get("superEvent") or {}).get("name") or "").strip()
    listed = fields.get("Competición", "")
    if not competition:
        competition = listed.split("·")[0].strip()
    if fields.get("Jornada"):
        rnd = "Jornada " + fields["Jornada"].split(" de ")[0].strip()
    elif fields.get("Ronda"):
        rnd = fields["Ronda"]
    elif (j := re.search(r"·\s*J(\d+)", listed)) is not None:
        rnd = f"Jornada {j.group(1)}"
    else:
        rnd = ""

    home_goals = away_goals = home_pens = away_pens = None
    goals: list[Goal] = []
    if finished:
        home_goals, away_goals, home_pens, away_pens = _scores(card)
        for side in _SIDE.finditer(card):
            listed_goals = _GOALS.search(side.group(2))
            if listed_goals is not None:
                goals += _goals(listed_goals.group(1), away if side.group(1) else home)
        goals.sort(key=_minute_key)

    home_xi, away_xi = _elevens(page, home, away) if finished else (None, None)
    listed_subs = _changes(page, home, away) if finished else []
    subs = [s for team, eleven in ((home, home_xi), (away, away_xi))
            for s in _right_way_round([c for c in listed_subs if c.team == team], eleven)]
    subs.sort(key=_minute_key)
    code = _CODE.search(card)
    start = (event.get("startDate") or "").strip()
    # A real ground comes with its address, and the site has one only for
    # Rōnin's own; an away fixture gets a made-up "Campo del <rival>" with none,
    # so only an addressed venue is kept. Without any, the narrator was free to
    # put a 10-0 in Rubí inside the "Cívitas Metropolitano".
    place = event.get("location") or {}
    town = ((place.get("address") or {}).get("addressLocality") or "").strip()
    return Match(
        fixture_id=f"match-{code.group(1)}" if code else slug,
        status="FT" if finished else "NS",
        home=home, away=away,
        home_goals=home_goals, away_goals=away_goals,
        home_pens=home_pens, away_pens=away_pens,
        home_logo=_crest((home_team.get("logo") or "").strip()),
        away_logo=_crest((away_team.get("logo") or "").strip()),
        venue=(place.get("name") or "").strip() if town else "", city=town,
        competition=f"{competition}. {rnd}" if rnd else competition,
        round=rnd,
        date=slug[-10:], kickoff=start,
        goals=goals,
        subs=subs,
        home_lineup=home_xi, away_lineup=away_xi,
    )


# ── the league table ─────────────────────────────────────────────────────
def parse_table(page: str) -> tuple[str, list[dict]]:
    """(league name, rows) of the standings page, rows shaped like
    espn.standings so the reel draws either. Columns are found by their heading,
    so a reordered table is still read right; one without them raises."""
    table = _TABLE.search(page)
    if table is None:
        raise LayoutChanged(f"no table on {_STANDINGS}")
    heads = [_text(h).lower() for h in re.findall(r"<th[^>]*>(.*?)</th>", table.group(1), re.S)]
    need = ("pj", "g", "e", "p", "gf", "gc", "pts")
    if not all(h in heads for h in need):
        raise LayoutChanged(f"the table on {_STANDINGS} has no {need} columns")
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", table.group(1), re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        name = re.search(r'<span class="nombre">(.*?)</span>', tr, re.S)
        if len(cells) != len(heads) or name is None:
            continue
        try:
            played, won, draw, lost, gf, ga, points = (
                int(_text(cells[heads.index(h)])) for h in need)
            rank = int(_text(cells[0]))
        except ValueError:
            continue
        crest = re.search(r'<img[^>]*src="([^"]+)"', tr)
        rows.append({"rank": rank, "team": _text(name.group(1)),
                     "flag": _crest(_html.unescape(crest.group(1))) if crest else "",
                     "played": played, "won": won, "draw": draw, "lost": lost,
                     "gf": gf, "ga": ga, "gd": gf - ga, "points": points})
    league = _LEAGUE.search(page)
    return (_text(league.group(1)) if league else ""), rows


def _row_of(rows: list[dict], team: str) -> dict | None:
    """The one row that is `team`, however its source spells it: the acta says
    "Peña Blaugrana Ramon Llorens" where the table says "PB Ramon Llorens". The
    words the two names share are weighed by how few rows carry them, so
    "Blaugrana" alone, which three clubs do, decides nothing. None on a tie."""
    words = _words(team)
    carried = [_words(r["team"]) for r in rows]
    scored = []
    for row, have in zip(rows, carried, strict=True):
        shared = words & have
        scored.append((sum(1 / sum(w in c for c in carried) for w in shared), row))
    scored.sort(key=lambda s: -s[0])
    if not scored or scored[0][0] < 0.9 or (len(scored) > 1 and scored[1][0] == scored[0][0]):
        return None
    return scored[0][1]


def is_ronin(team: str) -> bool:
    return "ronin" in _words(team)


class RoninDigitalSource(FootballDataSource):
    """Rōnin FC's season, read from the community site's match pages."""

    name = "ronindigital"

    def __init__(self, cfg=None):
        self.cfg = cfg
        self.base = (getattr(cfg, "RONIN_DIGITAL_BASE_URL", "") or _BASE).rstrip("/")
        self._slugs: dict[str, str] = {}      # fixture id -> slug, as pages are read

    # ------------------------------------------------------------------
    def _get(self, path: str, ttl: float) -> str:
        key = ("ronindigital", self.base, path)
        cached = cache.get(key, max_age=ttl)
        if cached is not None:
            return cached
        r = requests.get(f"{self.base}{path}", headers=_HEADERS, timeout=_TIMEOUT)
        if not r.ok:
            stale = cache.get_stale(key)
            if stale is not None:
                return stale      # a flaky community site must not stop the feed
            r.raise_for_status()
        cache.put(key, r.text)
        return r.text

    def _calendar(self) -> list[tuple[str, str]]:
        """(slug, day) of every match the season calendar links to, oldest first."""
        links = sorted(set(_LINK.findall(self._get(_FIXTURES, _TTL))),
                       key=lambda link: (link[1], link[0]))
        if not links:
            raise LayoutChanged(f"{self.name}: {self.base}{_FIXTURES} links to no match")
        return links

    def _match(self, slug: str) -> Match | None:
        path = f"{_FIXTURES}/{slug}"
        kept = cache.get(("ronindigital", self.base, path), max_age=_DONE_TTL)
        match = parse_match(slug, kept) if kept is not None else None
        if match is None or not match.is_finished:
            match = parse_match(slug, self._get(path, _TTL))
        if match is not None:
            self._slugs[str(match.fixture_id)] = slug
        return match

    # ------------------------------------------------------------------
    def fixtures_on(self, day: str | None = None) -> list[Match]:
        day = day or _date.today().isoformat()
        return [m for slug, d in self._calendar() if d == day
                if (m := self._match(slug)) is not None]

    def latest_finished(self, limit: int = 10) -> list[Match]:
        today = _date.today().isoformat()
        done = []
        for slug, day in reversed(self._calendar()):
            if day > today:
                continue
            match = self._match(slug)
            if match is not None and match.is_finished:
                done.append(match)
                if len(done) == limit:
                    break
        return done

    def fixture(self, fixture_id) -> Match:
        """The match with its goals. A played match is found by its number —
        straight away when this process has already read its page, otherwise by
        walking the calendar back from today; an upcoming one by its slug."""
        wanted = str(fixture_id)
        slug = self._slugs.get(wanted) or (None if wanted.startswith("match-") else wanted)
        if slug is not None and (m := self._match(slug)) is not None:
            return m
        today = _date.today().isoformat()
        for slug, day in reversed(self._calendar()):
            if day <= today and (m := self._match(slug)) is not None \
                    and str(m.fixture_id) == wanted:
                return m
        raise LookupError(f"{self.name}: no fixture '{wanted}'")

    # ------------------------------------------------------------------
    def match_on(self, day: str) -> Match | None:
        """The finished match of one calendar day, or None: a single club plays
        at most one."""
        return next((m for m in self.fixtures_on(day) if m.is_finished), None)

    def table_after(self, match: Match) -> list[dict]:
        """The league table as it stands right after `match`, or [] when the
        site's table cannot be shown to be exactly that.

        Same rule as espn.table_after, and for the same reason: the table is
        served as of now, and a wrong league position on screen is worse than
        none. Rōnin's record is added up from its own match pages — every league
        match of the season played so far, this one the last of them — and the
        table's row has to say the same, games, results and goals alike. Straight
        after full time the table is still a match short, days later it is a
        match ahead, and either way the numbers differ. Friendlies and the Copa
        Catalunya are not league matches and have no table.
        """
        league, rows = parse_table(self._get(_STANDINGS, _TTL))
        own = next((r for r in rows if is_ronin(r["team"])), None)
        if own is None or not league:
            return []
        today = _date.today().isoformat()
        played = [m for slug, day in self._calendar() if day <= today
                  and (m := self._match(slug)) is not None and m.is_finished
                  and m.competition.lower().startswith(league.lower())]
        if not played or played[-1].date != match.date:
            return []
        won = draw = gf = ga = 0
        for m in played:
            if m.home_goals is None or m.away_goals is None:
                return []
            mine, theirs = ((m.home_goals, m.away_goals) if is_ronin(m.home)
                            else (m.away_goals, m.home_goals))
            won, draw = won + (mine > theirs), draw + (mine == theirs)
            gf, ga = gf + mine, ga + theirs
        if (own["played"], own["won"], own["draw"], own["gf"], own["ga"]) != \
                (len(played), won, draw, gf, ga):
            return []
        # The rows carry the site's spelling; the reel highlights the two sides
        # by the name THIS match gives them.
        rival = match.away if is_ronin(match.home) else match.home
        other = _row_of([r for r in rows if r is not own], rival)
        if other is None:
            return []
        own["team"] = match.home if is_ronin(match.home) else match.away
        other["team"] = rival
        return rows
