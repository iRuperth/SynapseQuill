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

ONE MATCH PER DAY is the assumption this whole module rests on, and it is only
sound because both legs follow a SINGLE CLUB: a football club plays at most one
fixture in a calendar day, so a day is enough to tell "these are the same match"
without comparing team names the two providers spell differently ("Peña
Recreativa San Feliu Llobregat" against "Pª Rec San Feliu Llobregat"). Do not
reuse this for a whole-league feed.
"""

from datetime import UTC, datetime, timedelta

from pipeline.match_monitor import Match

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
        return self.primary.fixture(raw)
