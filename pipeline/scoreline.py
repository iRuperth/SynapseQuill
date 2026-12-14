"""
scoreline.py — which side each goal counts for, and the running score it leaves.

An own goal is filed under the side CREDITED with it, not the scorer's own:
ESPN does so on all 61 own goals in the match cache ("Own Goal by Mahmoud
Abunada, Qatar" is tagged Bosnia-Herzegovina), and the federation actas do the
same by column (see fcf.py). narrator._was_comeback flipped it back to "the
opponent", which handed every own goal to the wrong team — so the comeback it
reported, and the "¿qué les pareció la remontada?" the narration asked, could
describe a match that never happened.

Rather than trust a single convention for every source, the goals are read with
the credited-side convention first and the scorer's-side one second, and a
reading is kept only when it lands on the real final score. Goals that cannot be
made to add up — a feed with only some of the scorers — give None, and callers
then show no running score and claim no comeback rather than a wrong one.
"""

import re
import unicodedata

from .match_monitor import Goal, Match

_FILLER = {"fc", "cf", "cd", "ud", "sd", "rc", "rcd", "sc", "ac", "club", "de",
           "del", "la", "el", "a", "b", "c"}


def _words(name: str) -> set[str]:
    folded = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    return {w for w in re.split(r"[^a-z0-9]+", folded.lower()) if w and w not in _FILLER}


def side_of(match: Match, team: str) -> str | None:
    """match.home or match.away for a team name as an event spells it, or None.

    Exact first; otherwise one name's words containing the other's, so
    "Deportivo de A Coruña" finds "Deportivo" while "Real Madrid" never finds
    "Real Sociedad"."""
    if team in (match.home, match.away):
        return team
    words = _words(team)
    if not words:
        return None
    hits = [side for side in (match.home, match.away)
            if (w := _words(side)) and (w <= words or words <= w)]
    return hits[0] if len(hits) == 1 else None


def _credit(match: Match, goal: Goal, own_is_credited: bool) -> str | None:
    side = side_of(match, goal.team)
    if side is None or own_is_credited or "own" not in (goal.kind or "").lower():
        return side
    return match.away if side == match.home else match.home


def _reading(match: Match) -> bool | None:
    """True when the goals add up with own goals filed under the credited side,
    False when only the scorer's-side reading adds up, None when neither does."""
    final = (match.home_goals or 0, match.away_goals or 0)
    for own_is_credited in (True, False):
        home = away = 0
        for g in match.goals:
            side = _credit(match, g, own_is_credited)
            if side == match.home:
                home += 1
            elif side == match.away:
                away += 1
            else:
                break
        else:
            if (home, away) == final:
                return own_is_credited
    return None


def credited_side(match: Match, goal: Goal) -> str | None:
    """The side a goal counts for, or None when the goals do not add up."""
    reading = _reading(match)
    return None if reading is None else _credit(match, goal, reading)


def running_scores(match: Match, events) -> list[tuple[tuple[int, int], tuple[int, int]]] | None:
    """(score before, score after) for each (kind, event) pair in order — cards
    leave it unchanged — or None when the goals do not add up to the result."""
    reading = _reading(match)
    if reading is None:
        return None
    home = away = 0
    out = []
    for kind, ev in events:
        before = (home, away)
        if kind == "goal":
            side = _credit(match, ev, reading)
            if side == match.home:
                home += 1
            elif side == match.away:
                away += 1
        out.append((before, (home, away)))
    return out
