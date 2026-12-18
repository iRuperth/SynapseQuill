"""
espn.py — ESPN public (unofficial) API as a PRIMARY football data source.

Verified live (June 2026) to provide CURRENT-season data — La Liga 2025/26 and
the FIFA World Cup 2026 — with final scores AND scorers+minutes, for FREE with
no API key. This is what lets the app show recent matches (not old seasons).

League slug per competition (ESPN naming):
    esp.1         La Liga (Spanish Primera División)
    fifa.world    FIFA World Cup

Returns the shared Match/Goal/Card dataclasses so the pipeline stays
provider-agnostic. Undocumented API: cache responses and keep it best-effort.
"""

import math
import os
import re
import unicodedata
from datetime import date, timedelta

import requests

from pipeline.lineups import formation_from, rows_by_formation, rows_by_number
from pipeline.match_monitor import (Card, Goal, Kick, Lineup, Match, MissedPenalty, Player,
                                    Sub, Woodwork)

from .base import FootballDataSource
from .crests import crest_for

# A knockout tie can end in normal time (STATUS_FULL_TIME / STATUS_FINAL), after
# extra time (STATUS_FINAL_AET), or on penalties (STATUS_FINAL_PEN). ALL of these
# are "finished" — omitting the AET/PEN variants (the World Cup's round of 32
# onward) left decided-on-penalties matches looking still-in-progress forever, so
# the scheduler never generated or uploaded them.
#
# We DON'T collapse them all to "FT": the AET/PEN distinction is the only reliable
# signal that a level game was decided in extra time or on penalties. Collapsing
# to "FT" threw it away, so a 0-0 shootout that ESPN served WITHOUT a shootoutScore
# (home_pens/away_pens then stay None, so went_to_penalties is False) narrated as a
# plain draw. Mapping to "PEN"/"AET" keeps `status == "PEN"` as the narrator's
# fallback when the shootout score is missing. All three land in match_monitor's
# _FINISHED set, so is_finished stays True either way.
_FINISHED_STATES = {
    "STATUS_FULL_TIME": "FT", "STATUS_FINAL": "FT",
    "STATUS_FINAL_AET": "AET", "STATUS_FINAL_PEN": "PEN",
}

# Pull the cause out of an ESPN card sentence so the narrator can state it as a
# FACT (never invented): "... is shown the yellow card for a bad foul." ->
# "a bad foul". Returns "" when ESPN gives no reason, so nothing is fabricated.
_CARD_REASON_RE = re.compile(
    r"(?:shown the (?:yellow|red) card|is sent off|receives a (?:yellow|red) card)"
    r"\s+for\s+(.+?)\s*\.?\s*$", re.IGNORECASE)


def _minute(clock: dict | None, default: str) -> str:
    """An event's minute as '23' or '45+2'.

    ESPN writes stoppage time with an apostrophe on BOTH parts ("45'+2'"), so
    stripping only the trailing one left "45'+2" behind — which no minute parser
    reads, so every stoppage-time event sorted after the 90th minute: a goal in
    first-half added time was handed to the narrator, and to the comeback check,
    as the last thing that happened in the match. Dropping every apostrophe gives
    the same shape API-Football already uses.
    """
    value = str((clock or {}).get("displayValue", default) or default)
    return value.replace("'", "").strip() or default


def _colors(competitor: dict) -> tuple[str, ...]:
    """A competitor's team colours, primary first ('C8142F', '000000')."""
    team = competitor.get("team") or {}
    return tuple(c for c in (team.get("color"), team.get("alternateColor")) if c)


def _crest(competitor: dict, slug: str) -> str:
    """A competitor's crest, from ESPN or — for the small Copa del Rey clubs
    ESPN has none for, Zamora CF among them — from TheSportsDB by name."""
    team = competitor.get("team") or {}
    logos = team.get("logos") or []
    url = (logos[0].get("href") if logos else team.get("logo")) or ""
    return url or crest_for(team.get("displayName", ""), slug)


def _round_slug(season_name: str | None) -> str:
    """Knockout stage from the summary endpoint's season name.

    The SCOREBOARD gives the stage ready-made in season.slug ("quarterfinals").
    The SUMMARY endpoint does not carry that slug at all — it only names the
    season in prose, "2025-26 Spanish Copa del Rey, Quarterfinals", with the
    stage after the comma. Slugifying that tail reproduces the scoreboard's
    vocabulary exactly (verified across every stage of both the Copa del Rey and
    the Champions League, including "Knockout Round Playoffs"), which is what
    lets both code paths populate Match.round with the SAME strings — a filter
    keyed on "final" must not depend on which call built the Match.

    Returns "" when there is no comma, i.e. a plain league season with no stage.
    """
    name = (season_name or "").strip()
    if "," not in name:
        return ""
    return re.sub(r"[^a-z0-9]+", "-", name.rsplit(",", 1)[1].strip().lower()).strip("-")


def _card_reason(text: str | None) -> str:
    m = _CARD_REASON_RE.search((text or "").strip())
    return m.group(1).strip() if m else ""


# Who the foul was committed ON — recovered from the play-by-play commentary, so
# the narrator can say "por una falta sobre X" (a FACT, never invented). ESPN
# logs a booking's foul as two adjacent lines: "<victim> wins a free kick ..."
# immediately followed by "Foul by <carded player> (...)". Pairing those gives
# the victim. Only emitted when the adjacency is unambiguous (~37% of cards);
# the rest carry no victim and the narration simply omits it.
_WINS_FK_RE = re.compile(r"^(.+?)\s+\(.+?\)\s+wins a free kick", re.IGNORECASE)
_FOUL_BY_RE = re.compile(r"^Foul by\s+(.+?)\s+\(", re.IGNORECASE)


def _with_victim(reason: str, carded_player: str, victims: dict) -> str:
    """Append the foul victim to a FOUL reason when one was paired from the
    commentary: 'a bad foul' -> 'a bad foul on Enner Valencia'. Only for foul-type
    reasons (a victim makes no sense for hand ball / dissent / celebration), and
    only when the carded player matches a paired foul — otherwise the reason is
    returned unchanged so nothing is invented."""
    if not reason or "foul" not in reason.lower() and "tackle" not in reason.lower():
        return reason
    key = carded_player.split()[-1] if carded_player.split() else carded_player
    victim = victims.get(key)
    if victim and victim.split()[-1] != key:        # guard: not a self-match
        return f"{reason} on {victim}"
    return reason


def merge_second_yellow(cards: list[Card]) -> list[Card]:
    """Collapse a second-booking sending-off into ONE red card flagged as a
    double yellow, so the timeline draws a single 'yellow+yellow -> red' icon.

    A second yellow arrives as TWO key events on the same player and minute: a
    plain 'Yellow Card' AND a 'Red Card' whose text reads 'Second yellow card
    to ...'. Left as two cards the timeline draws both — and the stray yellow
    can be the icon shown, so an expulsion looks like a mere booking. We drop
    that duplicate yellow and mark the red as `second_yellow=True` so the
    graphics know it came from a double booking and the narrator can say
    'doble amarilla, expulsado'."""
    red_keys = {(c.player, c.minute) for c in cards
                if (c.color or "").lower() == "red"}
    out = []
    for c in cards:
        is_dup_yellow = ((c.color or "").lower() == "yellow"
                         and (c.player, c.minute) in red_keys)
        if is_dup_yellow:
            continue                                # drop the redundant yellow
        if (c.color or "").lower() == "red" and (c.player, c.minute) in red_keys \
                and any((o.player, o.minute) == (c.player, c.minute)
                        and (o.color or "").lower() == "yellow" for o in cards):
            c.second_yellow = True                  # this red WAS a double booking
        out.append(c)
    return out


def _card_victims(summary: dict) -> dict:
    """Map 'carded player surname' -> 'foul victim full name' from the commentary.
    Keyed by the carded player's LAST token so it lines up with the keyEvents
    display name regardless of accents/first-name differences across feeds."""
    com = [(c.get("text") or "").strip() for c in summary.get("commentary") or []]
    victims: dict = {}
    for i, line in enumerate(com):
        fb = _FOUL_BY_RE.match(line)
        if not fb or i == 0:
            continue
        prev = com[i - 1]
        w = _WINS_FK_RE.match(prev)
        if not w:
            continue
        fouler = fb.group(1).strip()
        victim = w.group(1).strip()
        # Key by the fouler's last token (a surname) — robust across feeds.
        key = fouler.split()[-1] if fouler.split() else fouler
        victims.setdefault(key, victim)
    return victims


def _goal_kind(ke: dict, ttype: str, text: str) -> str:
    """Classify a goal as 'Penalty' / 'Own Goal' / 'Normal Goal'. ESPN often
    leaves the boolean flags (penaltyKick / ownGoal) UNSET and only signals the
    type via the event's type label ('Penalty - Scored') or its sentence
    ('converts the penalty', 'own goal'). Reading all three keeps the kind
    correct — and stops the guardrail from rejecting a narration that rightly
    calls a penalty a penalty."""
    low = f"{ttype} {text}".lower()
    if ke.get("penaltyKick") or "penalty" in low or "from the penalty spot" in low:
        return "Penalty"
    if ke.get("ownGoal") or "own goal" in low:
        return "Own Goal"
    return "Normal Goal"


class EspnSource(FootballDataSource):
    name = "espn"

    def __init__(self, cfg):
        self.cfg = cfg
        # The profile's resolved slug (cfg.ESPN_SLUG) already applies the right
        # precedence: competition preset > profile.json > .env. Trust it so the
        # league chosen in the UI wins over the global ESPN_LEAGUE_SLUG default.
        # Fall back to the raw env only when no profile slug is available.
        self.slug = (getattr(cfg, "ESPN_SLUG", None)
                     or cfg.get_secret("ESPN_LEAGUE_SLUG")
                     or os.getenv("ESPN_LEAGUE_SLUG", "esp.1"))
        self.base = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{self.slug}"

    # ------------------------------------------------------------------
    def _get(self, path: str, params: dict, ttl: float | None = None) -> dict:
        from . import cache
        key = ("espn", self.slug, path, tuple(sorted(params.items())))
        cached = cache.get(key, max_age=ttl)
        if cached is not None:
            return cached
        r = requests.get(f"{self.base}/{path}", params=params, timeout=30)
        if not r.ok:
            stale = cache.get_stale(key)
            if stale is not None:
                return stale
            r.raise_for_status()
        data = r.json()
        cache.put(key, data)
        return data

    # ------------------------------------------------------------------
    def _event_to_match(self, ev: dict) -> Match:
        comp = (ev.get("competitions") or [{}])[0]
        competitors = {c.get("homeAway"): c for c in comp.get("competitors", [])}
        home, away = competitors.get("home", {}), competitors.get("away", {})

        def _name(c):
            return (c.get("team") or {}).get("displayName", "")

        def _score(c):
            try:
                return int(c.get("score"))
            except (TypeError, ValueError):
                return None

        def _pens(c):
            try:
                return int(c.get("shootoutScore"))
            except (TypeError, ValueError):
                return None

        venue = (comp.get("venue") or {})
        status = ((ev.get("status") or {}).get("type") or {}).get("name", "")
        return Match(
            fixture_id=int(ev["id"]) if str(ev.get("id", "")).isdigit() else ev.get("id"),
            status=_FINISHED_STATES.get(status) or status or "NS",
            home=_name(home), away=_name(away),
            home_goals=_score(home), away_goals=_score(away),
            home_pens=_pens(home), away_pens=_pens(away),
            home_logo=(home.get("team") or {}).get("logo", "") or "",
            away_logo=(away.get("team") or {}).get("logo", "") or "",
            venue=venue.get("fullName", "") or "",
            city=(venue.get("address") or {}).get("city", "") or "",
            country=(venue.get("address") or {}).get("country", "") or "",
            competition=(ev.get("league") or {}).get("name", "")
            or self._league_name(ev),
            round=((ev.get("season") or {}).get("slug") or ""),
            date=(ev.get("date", "") or "")[:10],
            kickoff=ev.get("date", "") or "",   # full ISO datetime (UTC)
            home_colors=_colors(home), away_colors=_colors(away),
        )

    @staticmethod
    def _league_name(ev: dict) -> str:
        # scoreboard puts the league name at the top level, not on the event.
        return ""

    # ------------------------------------------------------------------
    def _scoreboard(self, dates: str, ttl: float | None = None) -> list[Match]:
        data = self._get("scoreboard", {"dates": dates, "limit": 300}, ttl=ttl)
        league_name = ((data.get("leagues") or [{}])[0]).get("name", "")
        matches = []
        for ev in data.get("events", []):
            m = self._event_to_match(ev)
            if not m.competition:
                m.competition = league_name
            matches.append(m)
        return matches

    def fixtures_on(self, day: str | None = None) -> list[Match]:
        day = (day or date.today().isoformat()).replace("-", "")
        # Yesterday's and today's scoreboards are LIVE data: cache them for
        # only 60s — under the scheduler's poll interval — so a result is
        # seen moments after full time, not when the 6h snapshot expires.
        # ESPN is keyless and free, there is no quota to protect; older days
        # are final and keep the long default TTL.
        live = {(date.today() - timedelta(days=d)).strftime("%Y%m%d")
                for d in (0, 1)}
        return self._scoreboard(day, ttl=60 if day in live else None)

    def latest_finished(self, limit: int = 10) -> list[Match]:
        # Scan the last ~45 days; return the most recent finished matches.
        end = date.today()
        start = end - timedelta(days=45)
        rng = f"{start.strftime('%Y%m%d')}-{end.strftime('%Y%m%d')}"
        matches = self._scoreboard(rng)
        finished = [m for m in matches if m.is_finished]
        finished.sort(key=lambda m: (m.date or "", m.fixture_id or 0), reverse=True)
        return finished[:limit]

    def fixture(self, fixture_id) -> Match:
        data = self._get("summary", {"event": str(fixture_id)})
        header = (data.get("header") or {})
        comp = (header.get("competitions") or [{}])[0]
        competitors = {c.get("homeAway"): c for c in comp.get("competitors", [])}
        home, away = competitors.get("home", {}), competitors.get("away", {})

        def _name(c):
            return (c.get("team") or {}).get("displayName", "")

        def _score(c):
            try:
                return int(c.get("score"))
            except (TypeError, ValueError):
                return None

        def _pens(c):
            try:
                return int(c.get("shootoutScore"))
            except (TypeError, ValueError):
                return None

        gameinfo = (data.get("gameInfo") or {})
        venue = (gameinfo.get("venue") or {})
        league = (header.get("league") or {})
        status = ((comp.get("status") or {}).get("type") or {}).get("name", "")
        match = Match(
            fixture_id=int(fixture_id) if str(fixture_id).isdigit() else fixture_id,
            status=_FINISHED_STATES.get(status) or status or "FT",
            home=_name(home), away=_name(away),
            home_goals=_score(home), away_goals=_score(away),
            home_pens=_pens(home), away_pens=_pens(away),
            home_logo=_crest(home, self.slug), away_logo=_crest(away, self.slug),
            venue=venue.get("fullName", "") or "",
            city=(venue.get("address") or {}).get("city", "") or "",
            country=(venue.get("address") or {}).get("country", "") or "",
            competition=league.get("name", "") or "",
            round=_round_slug((header.get("season") or {}).get("name")),
            date=(header.get("date") or comp.get("date", "") or "")[:10],
            kickoff=header.get("date") or comp.get("date", "") or "",
            home_colors=_colors(home), away_colors=_colors(away),
        )
        match.goals, match.cards = self._events(data)
        match.stats = _team_stats(data)
        match.player_stats = _player_stats(data)
        match.missed_pens = _missed_penalties(data)
        match.woodwork = _woodwork(data, match.home, match.away)
        match.shootout = _shootout(data, match.home, match.away) if match.went_to_penalties else []
        match.notes = _key_notes(data)
        match.subs = _substitutions(data)
        match.home_lineup, match.away_lineup = _lineups(data)
        return match

    # ------------------------------------------------------------------
    @staticmethod
    def _events(summary: dict) -> tuple[list[Goal], list[Card]]:
        goals, cards = [], []
        victims = _card_victims(summary)
        for seq, ke in enumerate(summary.get("keyEvents", [])):
            ttype = (ke.get("type") or {}).get("text", "")
            minute = _minute(ke.get("clock"), "?")
            team = (ke.get("team") or {}).get("displayName", "")
            parts = ke.get("participants") or [{}]
            player = (parts[0].get("athlete") or {}).get("displayName", "Unknown")
            if ke.get("scoringPlay") or ttype == "Goal":
                text = (ke.get("text") or "").strip()
                goals.append(Goal(player=player, team=team, minute=minute,
                                  kind=_goal_kind(ke, ttype, text),
                                  description=text, seq=seq))
            elif "Card" in ttype or "card" in ttype.lower():
                color = "Red" if "Red" in ttype else "Yellow"
                cards.append(Card(player=player, team=team, minute=minute,
                                  color=color,
                                  reason=_with_victim(_card_reason(ke.get("text")),
                                                      player, victims), seq=seq))
        return goals, merge_second_yellow(cards)


# ---------------------------------------------------------------------------
# Optional enrichment from the match summary: team statistics + key notes.
# Both are best-effort and used only to make a FACTUAL narration richer; they
# never feed an invented claim (the narrator restates them, the guardrail still
# blocks anything not present in the facts).
# ---------------------------------------------------------------------------

# ESPN boxscore stat name -> our compact key. Only the stats a commentator
# actually narrates; the rest of the boxscore is ignored.
_STAT_KEYS = {
    "possessionPct": "possession", "possession": "possession",
    "totalShots": "shots", "shotsOnTarget": "shots_on",
    "wonCorners": "corners", "foulsCommitted": "fouls",
}


def _team_stats(summary: dict) -> dict:
    """{team_name: {possession, shots, shots_on, corners, fouls}} from the ESPN
    boxscore. Missing stats are simply absent; an empty dict means no boxscore
    (older or lower-profile fixtures), and the narration just omits stats."""
    out: dict = {}
    for t in (summary.get("boxscore") or {}).get("teams", []):
        name = (t.get("team") or {}).get("displayName", "")
        if not name:
            continue
        vals: dict = {}
        for s in t.get("statistics") or []:
            key = _STAT_KEYS.get(s.get("name", ""))
            if not key:
                continue
            raw = (s.get("displayValue") or "").replace("%", "").strip()
            try:
                vals[key] = float(raw) if "." in raw else int(raw)
            except ValueError:
                continue
        if vals:
            out[name] = vals
    return out


# ESPN roster stat name -> our key: the numbers the man of the match is picked by
# (see pipeline/mvp.py). Goals are not here — they are counted from the goal
# events, the same ones the reel shows — and ESPN files saves for keepers only.
_PLAYER_KEYS = {"goalAssists": "assists", "shotsOnTarget": "shots_on",
                "saves": "saves", "goalsConceded": "conceded"}


def _player_stats(summary: dict) -> dict:
    """{player: {"team", "assists", "shots_on", "conceded", and "saves" for a
    keeper}} for everyone who played, from the summary's rosters."""
    out: dict = {}
    for side in summary.get("rosters") or []:
        team = (side.get("team") or {}).get("displayName", "")
        for entry in side.get("roster") or []:
            name = (entry.get("athlete") or {}).get("displayName", "")
            if not name or not (entry.get("starter") or entry.get("subbedIn")):
                continue
            vals: dict = {"team": team}
            for s in entry.get("stats") or []:
                key = _PLAYER_KEYS.get(s.get("name", ""))
                try:
                    vals[key] = int(float(s.get("value")))
                except (TypeError, ValueError):
                    continue
            vals.pop(None, None)
            out[name] = vals
    return out


# Commentary lines worth surfacing that the goal/card key-events miss: a VAR
# overturn, a goal off the woodwork, and HOW a penalty was won (who drew it /
# who conceded it in the box). Matched on ESPN's own wording so nothing is
# invented; capped to keep the facts block tight. A penalty of the match that was
# not scored is NOT here: it is an event of its own, see _missed_penalties. The
# kicks of a shoot-out are, because the commentary is the only place ESPN has them.
_NOTE_RE = re.compile(
    r"\b(VAR|overturned|disallowed|ruled out|"
    r"off the (?:post|bar|crossbar)|draws a foul in the penalty area|"
    r"penalty conceded by)\b", re.IGNORECASE)
_NOT_SCORED = re.compile(r"^\s*penalty (?:saved|missed)\b", re.IGNORECASE)


def _key_notes(summary: dict, limit: int = 6) -> list[str]:
    """Short factual notes from the play-by-play commentary that the key events
    don't carry (VAR, woodwork, how a penalty was won, who missed in a shoot-out).
    Each is 'minute · text', in chronological order, capped at `limit` — the
    shoot-out apart, which is decided by its misses and told whole."""
    told = {" ".join((ke.get("text") or "").split()) for ke in summary.get("keyEvents") or []}
    notes: list[str] = []
    kicks: list[str] = []
    for c in summary.get("commentary") or []:
        text = " ".join((c.get("text") or "").split())
        if not text:
            continue
        if _NOT_SCORED.match(text):
            if text not in told:
                kicks.append(f"Penalty shoot-out · {text}")
        elif len(notes) < limit and _NOTE_RE.search(text):
            minute = _minute(c.get("time"), "")
            notes.append(f"{minute} · {text}" if minute else text)
    return notes + kicks


# ---------------------------------------------------------------------------
# Penalties that were not scored, substitutions and starting elevens.
# ---------------------------------------------------------------------------
# "Penalty saved. Yéremy Pino (Crystal Palace) right footed shot saved in the
# bottom left corner by Unai Marrero (Real Sociedad)." — and, for the rest,
# "Penalty missed. Harry Kane (England) right footed shot is close, but misses
# to the right." or "Penalty missed! Still Barcelona 0, Villarreal 2. Lamine
# Yamal (Barcelona) hits the right post with a left footed shot."
_PEN_SAVED = re.compile(r"^\s*penalty saved\b", re.IGNORECASE)
_PEN_KEEPER = re.compile(r"\bsaved\b.*?\bby\s+(.+?)\s*\([^()]*\)\s*\.?\s*$", re.IGNORECASE)
_PEN_WOODWORK = re.compile(r"\bhits the (?:left |right )?(?:post|bar|crossbar)\b",
                           re.IGNORECASE)


def _side_named(name: str, home: str, away: str) -> str:
    """The match's own name for a side the commentary calls something shorter:
    "Cartagena" -> "FC Cartagena"."""
    def fold(x):
        return unicodedata.normalize("NFKD", x).encode("ascii", "ignore").decode().lower()
    n = fold(name)
    for side in (home, away):
        f = fold(side)
        if n and (n in f or f in n):
            return side
    return name


# "Chidera Ejuke (Sevilla) hits the bar with a right footed shot from outside the
# box." A penalty that does is a "Penalty missed!" line, told as a missed penalty.
_WOODWORK = re.compile(r"^([^.!?()]+?)\s+\(([^()]+)\)\s+hits the "
                       r"(left post|right post|post|crossbar|bar)\b", re.IGNORECASE)


def _woodwork(summary: dict, home: str, away: str) -> list[Woodwork]:
    """Every shot in play that hit the post or the bar, at its minute. They used
    to reach the narrator only as notes, and with no scene the voice told FC
    Cartagena 1-1 Sevilla's two over whatever was on screen."""
    out = []
    for c in summary.get("commentary") or []:
        text = " ".join((c.get("text") or "").split())
        m = _WOODWORK.match(text)
        if not m or text.lower().startswith("penalty"):
            continue
        out.append(Woodwork(player=m.group(1).strip(),
                            team=_side_named(m.group(2), home, away),
                            minute=_minute(c.get("time"), "?"),
                            part=m.group(3).lower().replace("crossbar", "bar"),
                            description=text))
    return out


def _shootout(summary: dict, home: str, away: str) -> list[Kick]:
    """A penalty shoot-out kick by kick, scored and missed, from the summary's
    own list — the commentary notes carry only the misses. Names as the squad
    lists them where they can be found there."""
    names = {a.get("id"): a.get("displayName") for r in summary.get("rosters") or []
             for a in ((p.get("athlete") or {}) for p in r.get("roster") or [])}
    out = []
    for side in summary.get("shootout") or []:
        team = _side_named(side.get("team", ""), home, away)
        for shot in side.get("shots") or []:
            out.append(Kick(player=names.get(shot.get("playerId")) or shot.get("player", ""),
                            team=team, scored=bool(shot.get("didScore")),
                            number=int(shot.get("shotNumber") or 0)))
    return out


def _missed_penalties(summary: dict) -> list[MissedPenalty]:
    """Every penalty taken and not scored, from the key events.

    They used to reach the narrator only as a commentary note, and most misses
    never did: the note filter looked for "misses the penalty" while ESPN writes
    "Penalty missed", and a penalty past the sixth note was cut off — 10 of the
    13 misses in the match cache went untold. The outcome is read from the
    sentence, not from the event's type, because the type is sometimes wrong
    (a "Penalty - Missed" whose text reads "Penalty saved"). A terse line like
    "Jon Arrasate (Atlético Tordesillas) Penalty - Saved at 86'" is skipped: the
    player it names is the goalkeeper, and the taker is not given. A shoot-out
    kick is never a key event, so none of these is one; _key_notes has those.
    """
    out = []
    for seq, ke in enumerate(summary.get("keyEvents") or []):
        text = " ".join((ke.get("text") or "").split())
        if ke.get("shootout") or not _NOT_SCORED.match(text):
            continue
        parts = ke.get("participants") or [{}]
        player = (parts[0].get("athlete") or {}).get("displayName", "")
        if not player:
            continue
        saved = bool(_PEN_SAVED.match(text))
        keeper = _PEN_KEEPER.search(text) if saved else None
        out.append(MissedPenalty(
            player=player, team=(ke.get("team") or {}).get("displayName", ""),
            minute=_minute(ke.get("clock"), "?"),
            outcome="saved" if saved else "woodwork" if _PEN_WOODWORK.search(text) else "wide",
            keeper=keeper.group(1) if keeper else "", description=text, seq=seq))
    return out


def _substitutions(summary: dict) -> list[Sub]:
    """Every change, with who came on first: ESPN lists the two participants in
    that order on all 6340 substitutions in the match cache (checked against the
    rosters' own subbedIn/subbedOut), whatever the sentence looks like."""
    out = []
    for ke in summary.get("keyEvents") or []:
        if (ke.get("type") or {}).get("text") != "Substitution":
            continue
        names = [(p.get("athlete") or {}).get("displayName", "")
                 for p in ke.get("participants") or []]
        if len(names) < 2 or not all(names[:2]):
            continue
        out.append(Sub(on=names[0], off=names[1],
                       team=(ke.get("team") or {}).get("displayName", ""),
                       minute=_minute(ke.get("clock"), "?"),
                       injury="because of an injury" in (ke.get("text") or "").lower()))
    return out


# A last name that says nothing on its own: "Júnior" under the shirt of Luiz
# Júnior, or "Carlos" for Juan Carlos.
_NOT_A_SURNAME = {"junior", "jr", "neto", "filho", "jesus", "carlos", "paulo", "pedro",
                  "luis", "jose", "juan", "joao"}


def _shirt_name(athlete: dict) -> str:
    """The surname, or the whole name when the surname alone would not be him:
    a "Júnior", or somebody known by another name altogether (ESPN files Peque,
    of Sevilla, under "Fernández")."""
    full = (athlete.get("displayName") or "").strip()
    last = (athlete.get("lastName") or "").strip()
    folded = unicodedata.normalize("NFKD", last).encode("ascii", "ignore").decode().lower()
    return last if last and last in full and folded.strip(".") not in _NOT_A_SURNAME else full


def _place(entry: dict) -> int:
    place = str(entry.get("formationPlace") or "")
    return int(place) if place.isdigit() else 0


def _lineups(summary: dict) -> tuple[Lineup | None, Lineup | None]:
    """(home, away) starting elevens, each None unless all eleven are known."""
    found: dict[str, Lineup] = {}
    for side in summary.get("rosters") or []:
        starters, bench = [], []
        for entry in side.get("roster") or []:
            who = entry.get("athlete") or {}
            player = Player(name=who.get("displayName", ""),
                            label=_shirt_name(who),
                            number=str(entry.get("jersey") or ""),
                            position=((entry.get("position") or {}).get("abbreviation") or "")
                            if entry.get("starter") else "",
                            place=_place(entry) if entry.get("starter") else 0)
            (starters if entry.get("starter") else bench).append((player, who))
        if len(starters) != 11:
            continue
        # Two Fernández in one attack: both get their initial.
        labels = [p.label for p, _ in starters]
        for p, who in starters:
            if labels.count(p.label) > 1:
                p.label = who.get("shortName") or p.name
        eleven = [p for p, _ in starters]
        formation = side.get("formation") or ""
        rows = rows_by_formation(eleven, formation)
        if rows is None:
            formation = formation_from(eleven)
            rows = rows_by_formation(eleven, formation)
        if rows is None:
            formation = ""
            for p in eleven:
                p.position = ""
            rows = rows_by_number(eleven)
        found[side.get("homeAway", "")] = Lineup(
            team=(side.get("team") or {}).get("displayName", ""), rows=rows,
            formation=formation, bench=[p for p, _ in bench])
    return found.get("home"), found.get("away")


# ---------------------------------------------------------------------------
# League standings (a different ESPN host than the scoreboard one above).
# ---------------------------------------------------------------------------
# The scoreboard lives on site.api.espn.com, but standings are only served by
# the site.web.api host under /apis/v2 (the site.api path returns {}). So this
# is a standalone module function rather than an EspnSource method.
_STANDINGS_BASE = "https://site.web.api.espn.com/apis/v2/sports/soccer"


def standings(slug: str = "esp.1", max_age: float | None = None) -> list[dict]:
    """Flattened league table for an ESPN soccer slug (esp.1 = La Liga).

    Returns rows pre-sorted by rank. Cached per (slug, day); on a failed fetch
    falls back to the stale cache so the table still renders. `max_age` shortens
    the cache for a caller that needs the table as of right now.
    """
    from . import cache
    key = ("espn_standings", slug, date.today().isoformat())
    cached = cache.get(key, max_age=max_age)
    if cached is not None:
        return cached
    r = requests.get(f"{_STANDINGS_BASE}/{slug}/standings", timeout=30)
    if not r.ok:
        stale = cache.get_stale(key)
        if stale is not None:
            return stale
        r.raise_for_status()
    rows = _flatten_standings(r.json())
    cache.put(key, rows)
    return rows


def league_teams(slug: str = "esp.1") -> list[str]:
    """The clubs in a league this season, from its table (cached per day)."""
    return [row["team"] for row in standings(slug) if row.get("team")]


def _flatten_standings(data: dict) -> list[dict]:
    """ESPN standings JSON -> [{rank, team, abbr, flag, played, won, draw,
    lost, gf, ga, gd, points}], sorted by rank."""
    children = data.get("children") or [{}]
    entries = (children[0].get("standings") or {}).get("entries", [])
    out = []
    for e in entries:
        team = e.get("team") or {}
        stats = {s.get("name"): s for s in (e.get("stats") or [])}

        def _num(name, _stats=stats):
            s = _stats.get(name) or {}
            v = s.get("value")
            try:
                return int(v)
            except (TypeError, ValueError):
                return 0

        logos = team.get("logos") or []
        out.append({
            "rank": _num("rank"),
            "id": str(team.get("id", "") or ""),
            "team": team.get("displayName", ""),
            "abbr": team.get("abbreviation", ""),
            "flag": (logos[0].get("href") if logos else team.get("logo", "")) or "",
            "played": _num("gamesPlayed"),
            "won": _num("wins"),
            "draw": _num("ties"),
            "lost": _num("losses"),
            "gf": _num("pointsFor"),
            "ga": _num("pointsAgainst"),
            "gd": _num("pointDifferential"),
            "points": _num("points"),
        })
    out.sort(key=lambda r: r["rank"])
    return out


def table_after(match: Match, slug: str) -> list[dict]:
    """The league table as it stands right after `match`, or [] when ESPN's
    table cannot be shown to be exactly that.

    ESPN only serves the table as of NOW, which describes this match only while
    it is still each side's most recent game AND the table has already counted
    it. Both are checked against each club's own schedule: the match must be the
    latest completed fixture of both teams, and the table's games-played must
    equal the completed fixtures the schedule lists. A table not yet updated at
    full time, a re-render days later after both have played again, a cup with
    no table at all — each returns [] and the video leaves the table out,
    because a wrong league position stated on screen is worse than none.
    """
    event_id = str(match.fixture_id).rsplit("-", 1)[-1]
    try:
        rows = standings(slug, max_age=60)
    except Exception:  # noqa: BLE001
        return []
    by_name = {r["team"]: r for r in rows}
    for team in (match.home, match.away):
        row = by_name.get(team)
        if row is None or not row.get("id"):
            return []
        try:
            completed = _completed_fixtures(slug, row["id"])
        except Exception:  # noqa: BLE001
            return []
        if not completed or completed[-1] != event_id \
                or len(completed) != row["played"]:
            return []
    return rows


def _completed_fixtures(slug: str, team_id: str) -> list[str]:
    """Event ids of a team's completed fixtures in one competition, oldest first."""
    from . import cache
    key = ("espn_schedule", slug, team_id)
    data = cache.get(key, max_age=60)
    if data is None:
        r = requests.get(f"https://site.api.espn.com/apis/site/v2/sports/soccer/"
                         f"{slug}/teams/{team_id}/schedule", timeout=30)
        r.raise_for_status()
        data = r.json()
        cache.put(key, data)
    done = []
    for ev in data.get("events") or []:
        status = (((ev.get("competitions") or [{}])[0].get("status") or {})
                  .get("type") or {})
        if status.get("completed"):
            done.append((ev.get("date", ""), str(ev.get("id", ""))))
    return [event for _, event in sorted(done)]


# ---------------------------------------------------------------------------
# Where each goal came from: ESPN's full play-by-play (the "core" API).
# ---------------------------------------------------------------------------
# The summary only says a goal was "assisted by X with a cross"; the core API
# logs every pass, cross and shot of the match with Opta coordinates, so the
# assisting ball can be drawn from where it really started. Coordinates are
# from the acting team's point of view: X 0..100 toward the goal it attacks,
# Y 0..100 from its RIGHT touchline to its left (checked on 335 cached goals:
# shots "from the right side of the box" average Y 35, "left side" Y 62).
_CORE = "https://sports.core.api.espn.com/v2/sports/soccer/leagues"
_XY = ("fieldPositionX", "fieldPositionY", "fieldPosition2X", "fieldPosition2Y",
       "goalPositionY", "goalPositionZ")


def _athlete_id(participant: dict) -> str:
    ref = (participant.get("athlete") or {}).get("$ref", "")
    return ref.split("/athletes/")[-1].split("?")[0] if "/athletes/" in ref else ""


def _plays(slug: str, event_id: str) -> list[dict]:
    """Every play of a finished match, trimmed to what goal_geometry reads
    (the raw feed is ~2 MB a match; this keeps ~10%)."""
    from . import cache
    key = ("espn_plays_v2", slug, event_id)
    cached = cache.get(key, max_age=30 * 24 * 3600)
    if cached is not None:
        return cached
    plays, page, pages = [], 1, 1
    while page <= min(pages, 5):
        r = requests.get(f"{_CORE}/{slug}/events/{event_id}/competitions/{event_id}/plays",
                         params={"limit": 1000, "page": page}, timeout=30)
        r.raise_for_status()
        body = r.json()
        pages = body.get("pageCount") or 1
        for p in body.get("items") or []:
            team = (p.get("team") or {}).get("$ref", "")
            plays.append({"type": (p.get("type") or {}).get("text", ""),
                          "text": p.get("text", ""),
                          "team": team.split("/teams/")[-1].split("?")[0] if team else "",
                          "ids": [_athlete_id(x) for x in p.get("participants") or []],
                          "scoring": bool(p.get("scoringPlay")),
                          "shootout": bool(p.get("shootout")),
                          **{k: p.get(k) for k in _XY}})
        page += 1
    cache.put(key, plays)
    return plays


# Plays that move the ball from one place to another, and the restarts among
# them: a move begins at its restart, so the walk back stops there.
_BALL_MOVES = {"Pass", "Cross", "Free Kick", "Throw In", "Corner", "Goal Kick", "Kickoff"}
_RESTARTS = {"Free Kick", "Throw In", "Corner", "Goal Kick", "Kickoff"}
# The scoring side's own attempts that did not go in. The ball a goal came back
# off is part of the move: a shot the keeper parried, a header that fell to the
# scorer.
_SHOTS = {"Shot On Target", "Shot Blocked", "Shot Off Target", "Shot Hit Woodwork",
          "Penalty - Saved", "Penalty - Missed", "Penalty - Hit Woodwork"}
# What the other side does without ending the move: a tackle that missed, a duel
# in the air, the stop a shot came back off.
_GOES_ON = {"Attempted tackle", "Aerial", "Save", "Punch"}
# The most balls of a move that are drawn: past eight the diagram is a tangle,
# and a reel gives a goal six or seven seconds.
_MOVE_MOST = 8
# A goal the move is not drawn for: it starts at the spot or at the free kick.
_SET_SHOT = ("Penalty", "Goal - Free-kick")


def _passer(play: dict) -> str:
    """Who played a ball, from "Robert Navarro (Athletic Club) Cross at 8'" or
    "Attempt missed. Dani Vivian (Athletic Club) header…" — whose label read
    "ATTEMPT MISSED. DANI VIVIAN" on the pitch."""
    m = re.match(r"\s*(?:Attempt (?:missed|saved|blocked)\.\s*"
                 r"|Penalty (?:missed|saved)[.!]\s*(?:Still [^.]*\.\s*)?)?(.+?)\s+\(",
                 play.get("text") or "")
    return m.group(1) if m else ""


def _lofted(q: dict) -> bool:
    """A ball played through the air into the box: a cross, a corner, or a free
    kick sent in from distance (ESPN files that one as a "Free Kick", and the
    assist of Bil Nsongo's header for Deportivo was drawn along the grass)."""
    if q["type"] in ("Cross", "Corner"):
        return True
    if q["type"] != "Free Kick":
        return False
    x2, y2 = q["fieldPosition2X"], q["fieldPosition2Y"]
    reach = math.dist((q["fieldPositionX"], q["fieldPositionY"]), (x2, y2))
    return reach > 20 and x2 >= 83 and 21 <= y2 <= 79


def _walk_back(plays: list[dict], head: int, team: str, *, with_head: bool,
               most: int = 12) -> list[int]:
    """The scoring side's move leading to plays[head], as indexes, earliest
    first: every pass, cross, restart and attempt of the same possession — so a
    short corner shows the corner kick, a move from the back the goalkeeper's
    first ball, and a rebound the shot it came back off. A ball joins only if it
    ended where the next one began (give or take a carry); the walk stops at the
    other side's touch, at the restart or corner that started the move, or after
    `most` balls. `with_head` puts plays[head] itself last (the assist); without
    it the head is the goal."""
    chain = [head] if with_head else []
    at = plays[head]
    j = head - 1
    while j >= 0 and len(chain) < most and head - j <= 45:
        q = plays[j]
        if q["scoring"] or q["type"] == "Corner Awarded":
            break
        if team and q.get("team") and q["team"] != team:
            if q["type"] not in _GOES_ON:
                break
        elif (q["type"] in _BALL_MOVES or q["type"] in _SHOTS) \
                and q["fieldPosition2X"] is not None and q["fieldPositionX"] is not None:
            gap = math.dist((q["fieldPosition2X"], q["fieldPosition2Y"]),
                            (at["fieldPositionX"], at["fieldPositionY"]))
            if gap > 30:
                break
            chain.insert(0, j)
            at = q
            if q["type"] in _RESTARTS:
                break
        j -= 1          # a take-on or a touch by the same side is stepped over
    return chain


def _folded(name: str) -> set[str]:
    import unicodedata
    plain = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    return {w for w in re.split(r"[^a-z0-9]+", plain.lower()) if w}


_SCORER = re.compile(r"(?:Goal!.*?\d\.\s+|Own Goal by\s+)([^().,]+?)\s*(?:\(|,)")


def _scoring_play(plays: list[dict], candidates: list[int], player: str) -> int | None:
    """Which scoring play is this goal: the first one not yet taken that names
    its scorer first. The summary and the play-by-play do not always spell a
    man alike — "Raúl Martínez Moreno" scored for Mirandés and the commentary
    has "Raúl Martínez" — so a name made of the other's words is the same man;
    being named as the ASSISTER of a goal is not scoring it."""
    want = _folded(player)
    for i in candidates:
        m = _SCORER.search(plays[i]["text"] or "")
        said = _folded(m.group(1)) if m else set()
        if said and want and (said <= want or want <= said):
            return i
    # No readable scorer in the text: the name anywhere in it, as before.
    return next((i for i in candidates if player and player in (plays[i]["text"] or "")), None)


def goal_geometry(match: Match, slug: str) -> dict[int, dict]:
    """Where each goal of `match` was struck from, where it crossed the line
    and the move that led to it — keyed by index into match.goals:

        {"shot": (X, Y), "mouth": (Y, Z) | None, "volley": bool,
         "build": [{"from": (X, Y), "to": (X, Y), "cross": bool, "shot": bool, "by": name}],
         "assist": ((X1, Y1), (X2, Y2)) | None, "cross": bool}

    "build" is the scoring side's possession up to the goal, earliest first: the
    passes that fed it, the assist, and any attempt of its own the ball came
    back off ("shot": a parried shot, a header that fell to the scorer).
    "assist"/"cross" repeat the assister's last ball. Only what the play-by-play
    shows is given, so nothing is drawn on a guess. Own goals are left out (their
    coordinates belong to the other side). {} when the play-by-play cannot be
    had.
    """
    event_id = str(match.fixture_id).rsplit("-", 1)[-1]
    try:
        plays = _plays(slug, event_id)
    except Exception:  # noqa: BLE001 — a diagram is a bonus, never a failure
        return {}
    scoring = [i for i, p in enumerate(plays) if p["scoring"] and not p["shootout"]]
    used: set[int] = set()
    out: dict[int, dict] = {}
    for gi, g in enumerate(match.goals):
        if not g.player:
            continue
        idx = _scoring_play(plays, [i for i in scoring if i not in used], g.player)
        if idx is None:
            continue
        used.add(idx)
        if "own" in (g.kind or "").lower():
            continue
        p = plays[idx]
        if p["fieldPositionX"] is None or p["fieldPositionY"] is None:
            continue
        geo = {"shot": (p["fieldPositionX"], p["fieldPositionY"]),
               "mouth": ((p["goalPositionY"], p["goalPositionZ"])
                         if p["goalPositionY"] else None),
               "volley": p["type"].endswith("Volley"), "build": [], "assist": None,
               "cross": False}
        team = p.get("team", "")
        chain = [] if p["type"].startswith(_SET_SHOT) else \
            _walk_back(plays, idx, team, with_head=False, most=_MOVE_MOST)
        assister = p["ids"][1] if len(p["ids"]) > 1 else ""
        if assister:
            # The assist is the assister's last ball before the goal. When the
            # walk back from the goal did not reach it — the other side got a
            # touch in between — the move is walked back from the assist.
            ai = None
            for i in range(idx - 1, max(-1, idx - 13), -1):
                if plays[i]["scoring"]:
                    break
                if plays[i]["ids"][:1] == [assister] and plays[i]["fieldPosition2X"] is not None:
                    ai = i
                    break
            if ai is not None and ai not in chain:
                chain = _walk_back(plays, ai, team, with_head=True, most=_MOVE_MOST)
            if ai is not None:
                q = plays[ai]
                geo["assist"] = ((q["fieldPositionX"], q["fieldPositionY"]),
                                 (q["fieldPosition2X"], q["fieldPosition2Y"]))
                geo["cross"] = _lofted(q)
        geo["build"] = [{"from": (q["fieldPositionX"], q["fieldPositionY"]),
                         "to": (q["fieldPosition2X"], q["fieldPosition2Y"]),
                         "cross": _lofted(q), "shot": q["type"] in _SHOTS, "by": _passer(q)}
                        for q in (plays[i] for i in chain)]
        out[gi] = geo
    return out
