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
rebuild, every goal with its scorer, its minute and its side, penalties marked.
Cards are only counted on the page, never named, so none are read.

HOW IT IS READ.
    calendar   /partidos — every match of the season, played or not, as a link
               /partidos/<rival>-<YYYY-MM-DD>. The date in the link is the
               club's own calendar day, which is all fixtures_on needs.
    match      /partidos/<rival>-<YYYY-MM-DD> — a schema.org SportsEvent (teams,
               crests, kickoff, competition) and the result card: the score
               with any shoot-out in its <small>, one "goles" list per side
               (the column says whose goals they are: "lado" is the home side,
               "lado der" the away one), the state and the site's own match
               number. A played match's page is final, so it is cached for a
               month; any other for fifteen minutes.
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
from datetime import date as _date

import requests

from pipeline.match_monitor import Goal, Match

from . import cache
from .base import FootballDataSource

_BASE = "https://roninfc.digital"
_FIXTURES = "/partidos"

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


def _minute_key(goal: Goal) -> tuple[int, int]:
    base, _, extra = goal.minute.partition("+")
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
    )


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
