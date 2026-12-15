"""
fcf.py — Catalan amateur football (Rōnin FC), the club ESPN does not cover.

WHY NOT fcf.cat DIRECTLY: the Catalan federation is the origin of this data, but
its robots.txt says `Disallow: /api/`, so its JSON API is off limits to an
automated poller. This source therefore reads the club's public supporters site
(roninfc.fans), which republishes the federation's own match report — the
"acta" — and whose robots.txt allows automated access (`User-Agent: * / Allow: /`,
only /private/ disallowed, sitemap published). Verified 17 Aug 2026, and again
on 11 Oct 2026 after the site was rebuilt.

WHAT IT YIELDS: much more than a scoreline. The acta is the official record, so
a Tercera Catalana video gets the same factual richness as a LaLiga one:
    · goals with minute, scorer and side      "36'  PLANAS ANTOLINEZ, CARLES  Gol"
    · own goals, credited to the side that gained them
    · cards with minute and colour            "55'  GOMEZ PEREIRA, GERARD  Amarilla"
    · both starting elevens and benches, with shirt numbers ("Titulares")
    · kickoff, venue and both crests (the federation's own escut images)
What it does NOT have is possession/shot statistics, a goal description or the
substitutions (the second site has those, see fallback.py), so the narration
stays factual but leaner. Nor does it list cup ties: the results
page covers the league only, so a Copa Catalunya match reaches the channel
through the backup source (ronin_digital.py), with its score and scorers but
no names on the cards.

THE SITE WAS REBUILT, AND NOTHING SAID SO. The first version of this module read
acta links shaped "/resultados/partidos/acta/<season>/<sport>/<competition>/…"
out of the results page's markup. The 2026/27 links are "/competicio/acta/<n>",
the regex matched nothing, and an empty list is indistinguishable from "no
matches this month" — so fallback.FallbackSource handed the whole season to the
backup, and every Rōnin video from September on narrated a bare scoreline while
the acta with every scorer sat one click away. A page that no longer carries the
data read here now RAISES (LayoutChanged), so the fallback logs it on every poll.

HOW IT IS READ:
    listing    /resultados/partidos?temporada=<season>&mes=<YYYY-MM>
               One month per request. The page embeds that month's games as JSON
               in its React Server Component payload (`initialMonthGames`):
               names, score, kickoff, venue, crests and the acta link. They are
               decoded with a JSON parser rather than scraped from the markup.
               Asked for a month with no games, the site quietly serves another
               month instead, so the month it reports back is checked.
    acta       /resultados/partidos/<slug from the listing>
               Goals and cards, read from the "Cronología": one row per event,
               laid out [home column | minute | away column]. The column is the
               only thing that says whose event it is — the row names no club —
               and for an own goal it is the side CREDITED with the goal, not the
               scorer's own. Both were checked against all 27 league actas of
               2025/26: counting goals by column reproduces every final score.
    standings  /resultados/clasificacion
               The league's name ("3ª Catalana"), which the 2026/27 acta links no
               longer carry the way "…/tercera-catalana/…" did.

WAITING FOR THE ACTA: the site syncs results and match reports separately, so a
score can be listed before its acta has the goals. A listed result is therefore
only reported finished once its acta accounts for every goal or is marked
closed; filmed earlier, it would narrate the bare scoreline this source exists
to avoid. The wait is capped at _ACTA_GRACE after kickoff, so an acta that never
fills in still gets its video while the scheduler's two-day window can see it.

Fixture ids are the acta slug with "/" replaced by "_" ("competicio_acta_4116936"),
which is stable, reversible (so `fixture()` can rebuild the URL without any
lookup table) and safe as a filename.
"""

import json
import re
import unicodedata
from datetime import date as _date
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

import requests

from pipeline.lineups import rows_by_number
from pipeline.match_monitor import Card, Goal, Lineup, Match, Player

from . import cache
from .base import FootballDataSource

_BASE = "https://www.roninfc.fans"
_LISTING = "/resultados/partidos"
_STANDINGS = "/resultados/clasificacion"

# Identify ourselves honestly rather than impersonating a browser, and keep the
# poll gentle: this is a small community site, not a CDN-backed API.
_HEADERS = {"User-Agent": "F88tball/1.0 (football highlight generator; contact via repo)"}
_TIMEOUT = 30

# The listing is cheap and changes only on matchday; the acta of a finished game
# never changes once it is closed; the division changes once a season at most.
_LIST_TTL = 15 * 60          # 15 min
_ACTA_TTL = 30 * 24 * 3600   # a closed acta is final
_LEAGUE_TTL = 24 * 3600

# How long after kickoff a listed result waits for its acta. Twelve hours keeps
# even a late-evening kickoff inside the scheduler's yesterday-and-today window,
# so a report that never fills in costs the goals, never the video.
_ACTA_GRACE = timedelta(hours=12)

# A listed result whose acta does not have the goals yet. Deliberately NOT a
# finished status, so the scheduler keeps polling instead of filming it.
_AWAITING_ACTA = "AWAITING_ACTA"

# How far back `latest_finished` walks, one month per request: far enough to
# reach the last round before the summer break.
_LOOKBACK_MONTHS = 6

# Kickoffs are listed in UTC; the calendar day a match belongs to is the club's
# own. The backup source dates matches in local time, and FallbackSource pairs
# the two by day, so a late kickoff must not land on the next UTC day here.
_LOCAL = ZoneInfo("Europe/Madrid")

# The acta's state badge. A closed acta is the referee's final word.
_CLOSED = re.compile(r">\s*Acta\s+(?:cerrada|tancada)\s*<", re.I)


class LayoutChanged(RuntimeError):
    """The page no longer carries what this module reads. Raised instead of
    returning nothing — see the module docstring for what the silence cost."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", (s or "").lower())
                   if not unicodedata.combining(c)).strip()


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def slug_to_id(slug: str) -> str:
    """'/competicio/acta/4116936' -> 'competicio_acta_4116936'."""
    return slug.strip("/").replace("/", "_")


def id_to_path(fixture_id) -> str:
    """Inverse of slug_to_id, so a stored id can be re-fetched with no state."""
    return f"{_LISTING}/{str(fixture_id).replace('_', '/')}"


# ── reading the page ────────────────────────────────────────────────────────
def _rsc_payload(doc: str) -> str:
    """The page's React Server Component payload, decoded into one string.

    Next.js streams it as `self.__next_f.push([1,"…"])` chunks, each one a
    JavaScript string literal; decoded, they hold the JSON props the page was
    rendered from. A chunk that will not decode is skipped, not fatal.
    """
    out = []
    for chunk in re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', doc, re.S):
        try:
            out.append(json.loads(f'"{chunk}"'))
        except json.JSONDecodeError:
            continue
    return "".join(out)


def _prop(payload: str, key: str):
    """The JSON value of the first `"key":` in the payload, or None."""
    m = re.search(rf'"{re.escape(key)}"\s*:\s*', payload)
    if not m:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(payload, m.end())
    except json.JSONDecodeError:
        return None
    return value


# Elements that never have a closing tag, and ones whose content is not text.
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
         "meta", "source", "track", "wbr"}
_NOT_TEXT = {"script", "style", "svg", "template"}


class _El:
    """One element of a parsed page: just enough tree to walk the acta."""

    __slots__ = ("tag", "parent", "children")

    def __init__(self, tag: str, parent: "_El | None"):
        self.tag, self.parent, self.children = tag, parent, []

    def elements(self) -> list["_El"]:
        return [c for c in self.children if isinstance(c, _El)]

    def iter(self):
        for c in self.elements():
            yield c
            yield from c.iter()

    def strings(self) -> list[str]:
        """Each non-blank run of visible text below this element, in order."""
        out = []
        for c in self.children:
            if isinstance(c, _El):
                if c.tag not in _NOT_TEXT:
                    out += c.strings()
            elif c.strip():
                out.append(re.sub(r"\s+", " ", c).strip())
        return out

    def text(self) -> str:
        return " ".join(self.strings())


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.cur = _El("#document", None)

    def handle_starttag(self, tag, attrs):
        el = _El(tag, self.cur)
        self.cur.children.append(el)
        if tag not in _VOID:
            self.cur = el

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(_El(tag, self.cur))

    def handle_endtag(self, tag):
        # Close back to the matching open element; a stray end tag is ignored.
        el = self.cur
        while el is not None and el.tag != tag:
            el = el.parent
        if el is not None and el.parent is not None:
            self.cur = el.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def _parse_html(doc: str) -> _El:
    builder = _TreeBuilder()
    builder.feed(doc)
    builder.close()
    return builder.root


def _event(label: str) -> tuple[str, str, bool] | None:
    """What an acta event label means: ('goal', kind, False) or
    ('card', colour, second_yellow); None for anything else.

    The labels seen across every acta of 2025/26 and 2026/27 are "Gol", "Gol en
    propia", "Amarilla" and "Roja". The rest are the federation's other
    spellings (Catalan, penalties, a double booking), matched so that the day
    one of them first appears it is narrated rather than dropped. A goal label
    must be a WORD "gol", so a surname that merely starts with it is not one.
    """
    f = _fold(label)
    if f == "autogol" or re.match(r"gol\b", f):
        if "propia" in f or "auto" in f:
            return ("goal", "Own Goal", False)
        if "penal" in f:
            return ("goal", "Penalty", False)
        return ("goal", "Normal Goal", False)
    if "doble" in f or f in ("segunda amarilla", "segona groga"):
        return ("card", "Red", True)
    if f in ("amarilla", "groga"):
        return ("card", "Yellow", False)
    if f in ("roja", "vermella"):
        return ("card", "Red", False)
    return None


class _Acta:
    """What one acta page says: its header, and every goal and card by side."""

    def __init__(self):
        self.home = self.away = ""
        self.home_goals: int | None = None
        self.away_goals: int | None = None
        self.date = self.kickoff = ""
        self.closed = False
        # False when the page has no "Cronología" at all — a layout change, as
        # opposed to a match with nothing to report, which still has one.
        self.has_timeline = False
        # (side, minute, raw name, label), side being "home" or "away".
        self.events: list[tuple[str, str, str, str]] = []
        # Per side, home first: (starters, bench) as (shirt number, raw name).
        self.squads: list[tuple[list, list]] = []

    @classmethod
    def parse(cls, doc: str) -> "_Acta":
        acta = cls()
        acta.closed = bool(_CLOSED.search(doc))
        root = _parse_html(doc)

        # "Acta: <HOME> 0-5 <AWAY> | …", or "<HOME> vs <AWAY>" before kickoff.
        title = next((e.text() for e in root.iter() if e.tag == "title"), "")
        title = re.sub(r"^\s*Acta:\s*", "", title.split(" | ")[0])
        played = re.match(r"(.+?)\s+(\d{1,2})\s*-\s*(\d{1,2})\s+(.+)$", title)
        if played:
            acta.home, acta.away = played.group(1), played.group(4)
            acta.home_goals, acta.away_goals = int(played.group(2)), int(played.group(3))
        else:
            fixture = re.match(r"(.+?)\s+vs\.?\s+(.+)$", title, re.I)
            if fixture:
                acta.home, acta.away = fixture.group(1), fixture.group(2)

        # The header prints the local kickoff: "10/10/2026 18:00" (2026/27) or
        # "16-05-2026 20:00" (2025/26).
        when = re.search(r"\b(\d{2})[/-](\d{2})[/-](\d{4})\s+(\d{2}):(\d{2})\b", root.text())
        if when:
            d, mo, y, h, mi = map(int, when.groups())
            local = datetime(y, mo, d, h, mi, tzinfo=_LOCAL)
            acta.date = local.date().isoformat()
            acta.kickoff = local.astimezone(timezone.utc).isoformat()

        head = next((e for e in root.iter()
                     if e.tag == "h3" and _fold(e.text()) == "cronologia"), None)
        timeline = next((e for e in head.parent.iter() if e.tag == "ol"), None) if head else None
        acta.has_timeline = timeline is not None
        for row in (timeline.elements() if timeline else []):
            cells = [c for c in row.elements() if c.tag == "div"]
            if row.tag != "li" or len(cells) != 3:
                continue
            minute = re.sub(r"[^\d+]", "", cells[1].text())
            for side, cell in (("home", cells[0]), ("away", cells[2])):
                pieces = cell.strings()
                # The label follows the name in both columns; searching from
                # the end means a name is never mistaken for one.
                at = next((i for i in range(len(pieces) - 1, -1, -1)
                           if _event(pieces[i])), None)
                if at is None:
                    continue
                name = " ".join(pieces[:at] + pieces[at + 1:])
                acta.events.append((side, minute, name, pieces[at]))
        acta.squads = [cls._squad(e) for e in root.iter()
                       if e.tag == "div" and _fold(e.text()) == "titulares"]
        return acta

    @staticmethod
    def _squad(heading: "_El") -> tuple[list, list]:
        """(starters, bench) of the side whose "Titulares" heading this is: the
        blocks that follow it, each player a row of number then name. The staff
        come after under their own heading and have no number."""
        lists: dict[str, list] = {"titulares": [], "suplentes": []}
        into = None
        for el in heading.parent.elements():
            title = _fold(el.text())
            if title in lists:
                into = lists[title]
            elif title.startswith("cuerpo tecnico"):
                into = None
            elif into is not None:
                for row in el.elements():
                    pieces = row.strings()
                    if len(pieces) >= 2 and pieces[0].isdigit():
                        into.append((pieces[0], pieces[1]))
        return lists["titulares"], lists["suplentes"]

    def lineups(self, match: Match) -> tuple[Lineup | None, Lineup | None]:
        """Both elevens, home first, each None unless all eleven are listed."""
        sides: list[Lineup | None] = []
        for team, (starters, bench) in zip((match.home, match.away), self.squads, strict=False):
            first, rest = ([Player(name=_name(raw), label=_label(raw), number=n)
                            for n, raw in listed] for listed in (starters, bench))
            sides.append(Lineup(team=team, rows=rows_by_number(first), bench=rest)
                         if len(first) == 11 else None)
        sides += [None] * (2 - len(sides))
        return sides[0], sides[1]

    # ------------------------------------------------------------------
    def goal_count(self) -> tuple[int, int]:
        sides = [side for side, _m, _n, label in self.events
                 if (_event(label) or ("",))[0] == "goal"]
        return sides.count("home"), sides.count("away")

    def accounts_for(self, match: Match) -> bool:
        """True when this acta is the whole record of the listed result."""
        return self.closed or self.goal_count() == (match.home_goals, match.away_goals)

    def goals(self, match: Match) -> list[Goal]:
        out = []
        for side, minute, name, label in self.events:
            kind, value, _second = _event(label)
            if kind == "goal":
                out.append(Goal(player=_name(name), minute=minute, kind=value,
                                team=match.home if side == "home" else match.away))
        return out

    def cards(self, match: Match) -> list[Card]:
        out = []
        for side, minute, name, label in self.events:
            kind, colour, second = _event(label)
            # A booking with no name is the bench's (the acta prints the staff
            # member's role, not a player); there is nobody to attribute it to.
            if kind == "card" and name:
                out.append(Card(player=_name(name), minute=minute, color=colour,
                                second_yellow=second,
                                team=match.home if side == "home" else match.away))
        return out


# ── the source ──────────────────────────────────────────────────────────────
class FcfSource(FootballDataSource):
    """Rōnin FC's league fixtures and results, from the federation acta."""

    name = "fcf"

    def __init__(self, cfg=None):
        self.cfg = cfg
        self.base = (getattr(cfg, "FCF_BASE_URL", "") or _BASE).rstrip("/")
        # The club this feed is about. Only used to label things; the site is
        # already a single-club feed, and multi.py applies the real filter.
        self.team = getattr(cfg, "FCF_TEAM", "") or "Rōnin FC"
        # Matches already reported as waiting for their acta, so the log says
        # it once per match rather than once per poll.
        self._waiting: set[str] = set()

    # ------------------------------------------------------------------
    def _key(self, path: str) -> tuple:
        return ("fcf", self.base, path)

    def _get(self, path: str, ttl: float) -> str:
        key = self._key(path)
        cached = cache.get(key, max_age=ttl)
        if cached is not None:
            return cached
        r = requests.get(f"{self.base}{path}", headers=_HEADERS, timeout=_TIMEOUT)
        if not r.ok:
            stale = cache.get_stale(key)
            if stale is not None:
                return stale          # a flaky community site must not stop the feed
            r.raise_for_status()
        cache.put(key, r.text)
        return r.text

    def _acta_doc(self, path: str) -> str:
        """A closed acta is final and served from cache for a month. An open one
        is re-read as often as the listing, or a report fetched before it filled
        in would stand in for the finished one for weeks."""
        cached = cache.get(self._key(path), max_age=_ACTA_TTL)
        if cached is not None and _CLOSED.search(cached):
            return cached
        return self._get(path, _LIST_TTL)

    # ------------------------------------------------------------------
    def _league(self) -> str:
        """The league's name as the standings page heads it ("3ª Catalana").

        It names a video's competition, so its hashtags and title. Losing it
        costs those, not the video, so a failure here is logged and survived.
        """
        try:
            text = _parse_html(self._get(_STANDINGS, _LEAGUE_TTL)).text()
        except requests.RequestException as e:
            print(f"[fcf] could not read the league name ({e}) — left blank")
            return ""
        m = re.search(r"\bLiga\s+(.{2,40}?)\s+Clasificaci[oó]n\b", text)
        if not m:
            print(f"[fcf] WARNING: no league name on {_STANDINGS} — left blank")
            return ""
        return m.group(1).strip()

    def _competition(self, slug: str) -> str:
        """The competition a match belongs to, from its acta slug.

        2025/26 slugs spell it out ("/acta/2526/futbol-11/quarta-catalana/…")
        and are read positionally; friendlies are "/acta/2526/amistosos/<n>",
        where the last segment is just a counter. 2026/27 league slugs are
        "/competicio/acta/<n>" and carry no name at all, so it comes from the
        standings page — which is why a club moving up a division is still
        picked up with no code change.
        """
        parts = slug.strip("/").split("/")
        if any(p.startswith("amistos") for p in parts[:3]):
            return "Amistoso"
        if parts[0] == "acta" and len(parts) >= 4 and not parts[3].isdigit():
            return parts[3].replace("-", " ").title()
        if parts[0] == "competicio":
            return self._league()
        return ""

    def _from_game(self, game: dict) -> Match | None:
        """One `initialMonthGames` entry as a Match. No goals: those cost one
        request each and are only fetched by `fixture()`."""
        slug = (game.get("slug") or "").strip()
        home = (game.get("local_name") or "").strip()
        away = (game.get("away_name") or "").strip()
        if not slug or not home or not away:
            return None
        day = kickoff = ""
        try:
            start = datetime.fromisoformat(game.get("datetime") or "")
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            day = start.astimezone(_LOCAL).date().isoformat()
            kickoff = start.astimezone(timezone.utc).isoformat()
        except ValueError:
            pass
        hg, ag = _int(game.get("local_goals")), _int(game.get("away_goals"))
        finished = game.get("status") == "finished" and hg is not None and ag is not None
        return Match(
            fixture_id=slug_to_id(slug),
            status="FT" if finished else "NS",
            home=_club(home), away=_club(away),
            home_goals=hg if finished else None,
            away_goals=ag if finished else None,
            home_logo=(game.get("local_logo") or "").strip(),
            away_logo=(game.get("away_logo") or "").strip(),
            venue=(game.get("stadium") or "").strip(),
            competition=self._competition(slug),
            date=day, kickoff=kickoff,
        )

    def _month(self, month: str) -> list[Match]:
        """Every listed match of one calendar month ("2026-10")."""
        year, mon = int(month[:4]), int(month[5:7])
        # A season runs August to May and is named by the year it starts in.
        season = year if mon >= 7 else year - 1
        payload = _rsc_payload(self._get(f"{_LISTING}?temporada={season}&mes={month}",
                                         _LIST_TTL))
        games = _prop(payload, "initialMonthGames")
        if not isinstance(games, list):
            raise LayoutChanged(f"{self.name}: no match list on {_LISTING} — "
                                f"the site's layout has changed")
        if _prop(payload, "initialMonth") != month:
            return []         # no games that month: the site served another one
        return [m for m in map(self._from_game, games) if m is not None]

    # ------------------------------------------------------------------
    def _acta_ready(self, match: Match) -> bool:
        """True once the acta is the whole record of the listed result — or once
        waiting any longer would cost the video itself."""
        try:
            acta = _Acta.parse(self._acta_doc(id_to_path(match.fixture_id)))
            if acta.has_timeline and acta.accounts_for(match):
                return True
        except requests.RequestException:
            pass
        try:
            start = datetime.fromisoformat(match.kickoff)
        except ValueError:
            return True               # no kickoff to wait from: do not wait
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        if _now() >= start + _ACTA_GRACE:
            print(f"[fcf] {match.scoreline}: acta still incomplete "
                  f"{_ACTA_GRACE} after kickoff — filming it with what it has")
            return True
        if str(match.fixture_id) not in self._waiting:
            self._waiting.add(str(match.fixture_id))
            print(f"[fcf] {match.scoreline}: result listed, acta not complete "
                  f"yet — waiting for it")
        return False

    def fixtures_on(self, day: str | None = None) -> list[Match]:
        day = day or _date.today().isoformat()
        out = []
        for m in self._month(day[:7]):
            if m.date != day:
                continue
            if m.is_finished and not self._acta_ready(m):
                m.status = _AWAITING_ACTA
            out.append(m)
        return out

    def latest_finished(self, limit: int = 10) -> list[Match]:
        done: list[Match] = []
        month = _date.today().replace(day=1)
        for _ in range(_LOOKBACK_MONTHS):
            done += [m for m in self._month(month.strftime("%Y-%m")) if m.is_finished]
            if len(done) >= limit:
                break
            month = (month - timedelta(days=1)).replace(day=1)
        done.sort(key=lambda m: (m.date or "", str(m.fixture_id)), reverse=True)
        return done[:limit]

    # ------------------------------------------------------------------
    def fixture(self, fixture_id) -> Match:
        """One match with goals and cards, parsed from its acta."""
        path = id_to_path(fixture_id)
        acta = _Acta.parse(self._acta_doc(path))

        # The listing entry is the better record of names, crests and venue;
        # the acta alone is enough to film the match if it cannot be had.
        match = None
        if acta.date:
            try:
                match = next((m for m in self._month(acta.date[:7])
                              if str(m.fixture_id) == str(fixture_id)), None)
            except (requests.RequestException, LayoutChanged):
                match = None
        if match is None:
            match = Match(
                fixture_id=str(fixture_id),
                status="FT" if acta.home_goals is not None else "NS",
                home=_club(acta.home), away=_club(acta.away),
                home_goals=acta.home_goals, away_goals=acta.away_goals,
                competition=self._competition(path.removeprefix(_LISTING)),
                date=acta.date, kickoff=acta.kickoff,
            )
        if not acta.has_timeline:
            print(f"[fcf] WARNING: {path} has no Cronología — the acta layout "
                  f"has changed, so {match.scoreline} is narrated without its goals")
        match.goals = acta.goals(match)
        match.cards = acta.cards(match)
        match.home_lineup, match.away_lineup = acta.lineups(match)
        return match


# The federation register writes club names in caps, abbreviated, and often with
# the club type trailing after a comma ("ESPARREGUERA, C.E. A"). Spoken by the
# TTS and printed on the scoreboard that reads as shouting, so display names are
# rebuilt. The channel's own club is pinned to its brand spelling — the register
# says "RÖNIN" with a diaeresis, the club writes itself "Rōnin" with a macron.
_CLUB_FIXED = {
    "ronin futbol club a": "Rōnin FC",
    "ronin futbol club": "Rōnin FC",
}

# Club-type abbreviations that trail after a comma and belong in FRONT.
_CLUB_TYPES = {"c.e.", "u.e.", "f.c.", "c.f.", "a.e.", "c.d.", "u.d.", "a.d.",
               "c.p.", "e.f.", "s.d.", "ce", "ue", "fc", "cf", "ae", "cd", "ud",
               # Seen trailing 2026/27 rivals: "CAN RULL ROMULO TRONCHONI, CFU A",
               # "ESCOLA DE FUTBOL VILADECAVALLS, C. A".
               "cfu", "c."}

_CLUB_TYPES_UPPER = {t.upper() for t in _CLUB_TYPES}

_PARTICLES = {"de", "la", "del", "los", "las", "y", "i", "el", "d'", "dels"}

# Catalan football shorthand the register uses. These are SPOKEN by the TTS, so
# "Pª REC.SAN FELIU" left alone is read out as "pa rec punto san feliu".
_ABBREV = {
    "pª": "Peña", "penya": "Peña", "pena": "Peña",
    "barc.": "Barcelonista", "rec.": "Recreativa", "agrup.": "Agrupació",
    "at.": "Atlético", "atl.": "Atlético", "esp.": "Esportiu",
    "mpal.": "Municipal", "ct.": "Centre", "assoc.": "Associació",
}


def _expand(s: str) -> str:
    """Split run-together abbreviations and spell them out.

    "REC.SAN FELIU" -> "Recreativa SAN FELIU". A space is inserted after a dot
    only when what precedes it is more than one letter, so genuine initialisms
    ("C.E.", "U.E.") are left intact.
    """
    s = re.sub(r"(?<=\w{2})\.(?=[A-Za-zÀ-ÿ])", ". ", s)
    return " ".join(_ABBREV.get(w.lower(), w) for w in s.split())


def _club(raw: str) -> str:
    """'ESPARREGUERA, C.E. A' -> 'C.E. Esparreguera'; 'Pª BARC. SANT VICENÇ
    HORTS B' -> 'Peña Barc. Sant Vicenç Horts B'.

    A reserve-team letter is meaningful (B/C are different teams) and is kept;
    a trailing "A" is dropped, since the first team is just the club.
    """
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s:
        return ""
    if _fold(s) in _CLUB_FIXED:
        return _CLUB_FIXED[_fold(s)]

    # Peel off a trailing squad letter before any other reshaping.
    squad = ""
    m = re.match(r"^(.*?)\s+([A-D])$", s)
    if m:
        s, squad = m.group(1), m.group(2)

    # "ESPARREGUERA, C.E." -> "C.E. ESPARREGUERA"
    if "," in s:
        head, _, tail = s.rpartition(",")
        if tail.strip() and tail.strip().lower().rstrip(" ") in _CLUB_TYPES:
            s = f"{tail.strip()} {head.strip()}"

    s = _expand(s)
    words = []
    for w in s.split():
        low = w.lower()
        if low in _CLUB_TYPES or re.fullmatch(r"[A-Z]\.([A-Z]\.)+", w):
            words.append(w.upper())            # keep C.E. / U.E. as initials
        # A particle is lower-case only INSIDE the name: the first word after
        # the club type opens it ("C.F. La Romanica", not "C.F. la Romanica").
        elif words and words[-1] not in _CLUB_TYPES_UPPER and low in _PARTICLES:
            words.append(low)
        elif w.isdigit():
            words.append(w)
        else:
            words.append(w[:1].upper() + w[1:].lower())
    out = " ".join(words)
    # "B"/"C" name a distinct reserve side and must survive; "A" is the first
    # team, where the letter is federation bookkeeping, not part of the name.
    if squad and squad != "A":
        out = f"{out} {squad}"
    return out


def _name(raw: str) -> str:
    """'JIMENEZ MOYA, DIEGO' -> 'Diego Jimenez Moya'.

    The acta prints SURNAMES, FORENAME in caps. Left as-is the narration would
    shout a surname-first name at the viewer, and the TTS would read the comma
    as a pause mid-name.
    """
    raw = re.sub(r"\s+", " ", (raw or "").strip(" -")).strip()
    if not raw:
        return ""
    if "," in raw:
        surnames, _, forenames = raw.partition(",")
        raw = f"{forenames.strip()} {surnames.strip()}"
    # Title-case, but keep the Spanish/Catalan particles lower ("de la Barca").
    small = {"de", "la", "del", "los", "las", "y", "i", "van", "der", "el"}
    words = [w for w in raw.split() if w]
    out = [w.capitalize() if (i == 0 or w.lower() not in small) else w.lower()
           for i, w in enumerate(words)]
    return " ".join(out)


def _label(raw: str) -> str:
    """'SORIANO GOMEZ, DAVID' -> 'Soriano', 'EL MENSSOURI CHAHMOUT, IMAD' ->
    'El Menssouri': the first surname, for under a shirt on the pitch."""
    surnames = _name((raw or "").partition(",")[0]).split()
    for i, word in enumerate(surnames):
        if word.lower() not in {"de", "la", "del", "los", "las", "el", "van", "der", "san"}:
            return " ".join(surnames[:i + 1])
    return " ".join(surnames)
