"""
fallback.py — two sources for the SAME single club, one preferred.

Not to be confused with multi.py, which merges DIFFERENT competitions into one
feed. This pairs two providers that report the same club's matches, so the feed
survives one of them going quiet without the club appearing twice.

WHY IT EXISTS. Rōnin FC has two public sources and neither is sufficient alone:

    roninfc.fans (fcf.py)      the federation acta republished — scorers,
                               minutes, cards, referee. Far richer. But on
                               4 Sep 2026 it carried nothing at all of the
                               2026/27 season, not even the calendar.
    roninfc.digital            the score, crests, kickoff and (since its
                               December rebuild) the scorers, but no names on
                               the cards. It had the full Tercera Catalana
                               fixture list while the other was still showing
                               May, and it posts a result the day it is played.

So the acta is the PRIMARY and stays the one that gets narrated whenever it has
the result; the second source is there to guarantee a match is noticed at all.
A video naming every booking is better than one that does not — and both are
better than silence, which is what the channel had.

A DAY THE PRIMARY SITS ON. roninfc.fans lists a fixture weeks ahead and then
takes its time over the result: on 14 Dec it still showed Rōnin FC - San Lorenzo,
played the day before and won 10-0, as not yet played. Waiting for it is right
for a few hours and fatal after a day, because the scheduler only ever looks at
yesterday and today — PD Pajaril 0-4 Rōnin FC on 28 Nov waited its way out of
that window and was never filmed. So once _PRIMARY_GRACE has passed since
kickoff, a finished match from the backup takes a day the primary still has no
result for.

WHAT THE ACTA LEAVES OUT. It lists both elevens but no substitution, and the
backup's page has every one with its minute. So a match narrated from the acta
borrows them from the backup's page of the same day (see _complete), under the
acta's own spelling of each player — the shirt number and the surname together
are what tie the two lists — or a goal by "Sofian Louah Mhand Yamna" would be
followed by "S. Louah" coming off.

ONE MATCH PER DAY is the assumption this whole module rests on, and it is only
sound because both legs follow a SINGLE CLUB: a football club plays at most one
fixture in a calendar day, so a day is enough to tell "these are the same match"
without comparing team names the two providers spell differently ("Peña
Recreativa San Feliu Llobregat" against "Pª Rec San Feliu Llobregat"). Do not
reuse this for a whole-league feed.
"""

import re
import unicodedata
from datetime import UTC, datetime, timedelta

from pipeline.lineups import rows_by_number
from pipeline.match_monitor import Lineup, Match

from .base import FootballDataSource

# How long after kickoff the primary keeps a day it lists but has no result for.
# Long enough for the acta's usual delay (fcf.py itself waits up to twelve hours
# for one), short enough that even a late-evening kickoff is handed over while
# the scheduler's yesterday-and-today window can still see it.
_PRIMARY_GRACE = timedelta(hours=16)


def _now() -> datetime:
    return datetime.now(UTC)


def _overdue(match: Match) -> bool:
    """Whether `match` kicked off more than _PRIMARY_GRACE ago. A match with no
    readable kickoff is never overdue: the primary keeps its day."""
    try:
        kickoff = datetime.fromisoformat(match.kickoff)
    except (TypeError, ValueError):
        return False
    if kickoff.tzinfo is None:
        return False
    return _now() - kickoff > _PRIMARY_GRACE


def _squad(lineup: Lineup | None) -> list:
    return [*lineup.players, *lineup.bench] if lineup is not None else []


def _numbered(lineup: Lineup | None) -> dict:
    """Shirt number -> player, for the numbers only one player of the side
    wears. Amateur sheets do repeat them (CEF Viladecavalls fielded two 12s)."""
    squad = _squad(lineup)
    numbers = [p.number for p in squad]
    return {p.number: p for p in squad if p.number and numbers.count(p.number) == 1}


def _words(name: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z]+", plain)


def _agree(short: str, full: str) -> bool:
    """Whether the backup's "G. Nolla" or "Dani Pérez" can be the acta's "Gerard
    Nolla i Salvans" or "Daniel Perez Agudo": its surname is one of the acta's
    words, and an initial before it starts another."""
    s, f = _words(short), _words(full)
    if not s or s[-1] not in f:
        return False
    return len(s) == 1 or len(s[0]) > 1 or any(w.startswith(s[0]) for w in f if w != s[-1])


def _same_player(mine: Lineup | None, theirs: Lineup | None) -> dict[str, str]:
    """The backup's spelling of each player -> the primary's: the one under the
    same shirt number when the names agree, otherwise the only player of the
    side whose name does.

    The number alone is not enough. The two sources disagree on a rival's
    numbers in two of the five matches both have, and matching on it gave
    Viladecavalls 1-2 Rōnin "Pol Homs Mayor comes on" for "G. Costa" — Homs had
    started and scored — and a 61' card with "Raul" coming on twice. A name two
    of the side's players share ("A. Romanos", twice), or one that nobody's
    agrees with, maps to nobody and keeps the backup's spelling."""
    ours = _numbered(mine)
    squad = _squad(mine)
    spelled = [p.name for p in _squad(theirs)]
    out = {}
    for p in _squad(theirs):
        if spelled.count(p.name) != 1:
            continue
        same = ours.get(p.number) if p.number else None
        if same is not None and _agree(p.name, same.name):
            out[p.name] = same.name
            continue
        named = [q for q in squad if _agree(p.name, q.name)]
        if len(named) == 1:
            out[p.name] = named[0].name
    taken = list(out.values())
    return {k: v for k, v in out.items() if taken.count(v) == 1}


def _borrow_positions(mine: Lineup, theirs: Lineup) -> None:
    """Lay the primary's eleven out by the squad positions the backup files its
    players under, when it has them and both agree on who started — by number
    and by name, since the label drawn under each shirt is the backup's too."""
    known = {n: p for n, p in _numbered(theirs).items() if p in theirs.players}
    eleven = mine.players
    if not any(p.position for p in known.values()) or \
            {p.number for p in eleven} != set(known) or \
            not all(_agree(known[p.number].name, p.name) for p in eleven):
        return
    for p in eleven:
        p.position, p.label = known[p.number].position, known[p.number].label
    order = [p.number for p in theirs.players]
    mine.rows = rows_by_number(sorted(eleven, key=lambda p: order.index(p.number)))


def _renamed(lineup: Lineup | None, team: str) -> Lineup | None:
    if lineup is not None:
        lineup.team = team
    return lineup


class FallbackSource(FootballDataSource):
    """`primary` if it knows about the day, otherwise `backup`."""

    name = "fallback"

    def __init__(self, primary: FootballDataSource, backup: FootballDataSource,
                 filmed=None):
        self.primary = primary
        self.backup = backup
        # Ids from the backup are namespaced with its provider name so `fixture()`
        # can route a lookup back to the source that issued it. The primary's ids
        # are left untouched, so nothing that already exists on disk changes
        # meaning: an FCF acta id stays exactly what it always was.
        self._tag = f"{backup.name}-"
        # Days already served by the backup. Once a match has been filmed from
        # the scoreline, the primary publishing its acta hours later must NOT
        # produce a SECOND video of the same game — the ids differ, so the
        # scheduler's processed-set could not catch it on its own.
        self._served_by_backup: set[str] = set()
        # The set above is memory only, and memory is not enough: the
        # scheduler's first pass after a restart sweeps a whole week, so a day
        # the backup filmed before the restart would be handed to the primary
        # and filmed again. `filmed(id)` says whether a backup-issued id (as
        # tagged here) already has a video on disk — the same evidence the
        # scheduler seeds its processed-set from — and such a day stays the
        # backup's. PB Ramon Llorens 0-5 Rōnin FC was exactly that: filmed from
        # the backup while the acta parser was broken, then listed by the
        # repaired one under a different id.
        self._filmed = filmed or (lambda fixture_id: False)

    # ------------------------------------------------------------------
    def _tagged(self, match: Match) -> Match:
        if match is not None and not str(match.fixture_id).startswith(self._tag):
            match.fixture_id = f"{self._tag}{match.fixture_id}"
        return match

    def _merge(self, primary: list[Match], backup: list[Match]) -> list[Match]:
        """Primary's matches, plus backup's only for days primary cannot cover.

        "Cannot cover" is deliberately generous to the primary: a day it lists at
        all is its own, even if the fixture has not finished yet, because its
        acta is worth waiting a few hours for. The exceptions are a day the
        backup has ALREADY served, in this process or before a restart — see
        `_served_by_backup` and `_filmed` — and a day the primary still has no
        result for when the backup's match finished and kicked off more than
        _PRIMARY_GRACE ago.
        """
        known = {m.date for m in primary if m.date}
        decided = {m.date for m in primary if m.date and m.is_finished}
        out = list(primary)
        for m in backup:
            if not m.date:
                continue
            if m.date in known and m.date not in self._served_by_backup:
                late = m.is_finished and m.date not in decided and _overdue(m)
                if not late and not self._filmed(f"{self._tag}{m.fixture_id}"):
                    continue
                self._served_by_backup.add(m.date)
            if m.is_finished:
                self._served_by_backup.add(m.date)
            out.append(self._tagged(m))
        # A day the backup has taken over must not ALSO come through the primary,
        # or the same match is filmed twice under two different ids.
        return [m for m in out
                if not (m.date in self._served_by_backup
                        and not str(m.fixture_id).startswith(self._tag))]

    def _safe(self, call, source) -> list[Match]:
        """One dead source must not take the pair down — that is the point."""
        try:
            return list(call(source) or [])
        except Exception as e:  # noqa: BLE001
            print(f"[fallback] '{source.name}' failed ({e}) — skipped")
            return []

    # ------------------------------------------------------------------
    def fixtures_on(self, day: str | None = None) -> list[Match]:
        return self._merge(self._safe(lambda s: s.fixtures_on(day), self.primary),
                           self._safe(lambda s: s.fixtures_on(day), self.backup))

    def latest_finished(self, limit: int = 10) -> list[Match]:
        merged = self._merge(
            self._safe(lambda s: s.latest_finished(limit), self.primary),
            self._safe(lambda s: s.latest_finished(limit), self.backup))
        merged = [m for m in merged if m.is_finished]
        merged.sort(key=lambda m: (m.date or "", str(m.fixture_id)), reverse=True)
        return merged[:limit]

    def fixture(self, fixture_id) -> Match:
        raw = str(fixture_id)
        if raw.startswith(self._tag):
            return self._tagged(self.backup.fixture(raw[len(self._tag):]))
        return self._complete(self.primary.fixture(raw))

    def _complete(self, match: Match) -> Match:
        """The primary's match with the substitutions, and the squad positions
        that lay out an eleven, that only the backup has. Best-effort: a backup
        that is down, or has no such match, costs those and nothing else."""
        if match is None or not match.is_finished or match.subs or not match.date:
            return match
        try:
            other = next((m for m in self.backup.fixtures_on(match.date)
                          if m.is_finished), None)
        except Exception as e:  # noqa: BLE001
            print(f"[fallback] no substitutions for {match.scoreline}: "
                  f"'{self.backup.name}' failed ({e})")
            return match
        # Same day is the same match (see above), and the same result in the
        # same order is what makes it safe to take a side's changes as its own.
        if other is None or (other.home_goals, other.away_goals) != \
                (match.home_goals, match.away_goals):
            return match
        names: dict[str, dict[str, str]] = {}
        for side, mine, theirs in ((match.home, match.home_lineup, other.home_lineup),
                                   (match.away, match.away_lineup, other.away_lineup)):
            names[side] = _same_player(mine, theirs)
            if mine is not None and theirs is not None:
                _borrow_positions(mine, theirs)
        for s in other.subs:
            s.team = match.home if s.team == other.home else match.away
            s.on = names[s.team].get(s.on, s.on)
            s.off = names[s.team].get(s.off, s.off)
        match.subs = other.subs
        match.home_lineup = match.home_lineup or _renamed(other.home_lineup, match.home)
        match.away_lineup = match.away_lineup or _renamed(other.away_lineup, match.away)
        return match
