"""
lineups.py — turn a provider's list of starters into rows on a pitch, and the
substitutions into the changes the narrator tells one by one.

Two kinds of source, and they must not be drawn as if they were the same:

    ESPN            the formation ("4-2-3-1") and every starter's position in it
                    ("CD-L", "AM-R"). The rows are the real ones: checked on the
                    1330 elevens in the match cache, all with eleven starters, a
                    shirt number and a place in the formation.
    the Catalan     eleven names and shirt numbers. roninfc.digital also files
    tiers           Rōnin's own players under their squad position (Portería,
                    Defensa, ...), the rivals' under nothing at all. There is no
                    formation to report, so `formation` stays empty, the rows are
                    only a readable layout, and the video says so.

Pure functions over the dataclasses; nothing here fetches anything.
"""

import re
from dataclasses import dataclass, field

from .match_monitor import Lineup, Match, Player, Sub

# ESPN position -> how far up the pitch it plays. Only the ORDER matters: the
# formation's own digits decide where one row ends and the next begins, which is
# why "LM" can be half of a double pivot in a 4-2-3-1 and a winger in a 4-4-2.
_DEPTH = {"G": 0.0, "CD": 1.0, "LB": 1.0, "RB": 1.0, "LWB": 1.2, "RWB": 1.2,
          "SW": 2.0, "DM": 2.2, "CM": 3.0, "LM": 3.1, "RM": 3.1, "M": 3.1,
          "AM": 4.0, "LF": 5.0, "RF": 5.0, "CF": 5.0, "LCF": 5.0, "RCF": 5.0,
          "F": 5.3}
_WIDE = {"LB": -2, "LWB": -2, "LM": -2, "LF": -2, "LCF": -1,
         "RB": 2, "RWB": 2, "RM": 2, "RF": 2, "RCF": 1}


def _depth(position: str) -> float:
    return _DEPTH.get(position.split("-")[0], 3.1)


def _across(position: str) -> int:
    """-2 (left touchline) .. 2 (right), from the side's own point of view."""
    base, _, half = position.partition("-")
    return _WIDE.get(base, 0) + {"L": -1, "R": 1}.get(half, 0)


def formation_digits(formation: str) -> list[int]:
    """'4-2-3-1' -> [4, 2, 3, 1]; [] unless it adds up to ten outfield players."""
    digits = [int(d) for d in re.findall(r"\d+", formation or "")]
    return digits if sum(digits) == 10 else []


def rows_by_formation(players: list[Player], formation: str) -> list[list[Player]] | None:
    """The eleven in the rows of their formation, or None when the data does not
    add up to one (not eleven players, no goalkeeper, digits that are not ten)."""
    digits = formation_digits(formation)
    keepers = [p for p in players if p.position == "G"]
    if not digits or len(players) != 11 or len(keepers) != 1:
        return None
    outfield = sorted((p for p in players if p.position != "G"),
                      key=lambda p: _depth(p.position))
    rows, at = [keepers], 0
    for n in digits:
        rows.append(sorted(outfield[at:at + n], key=lambda p: _across(p.position)))
        at += n
    return rows


# Squad positions as roninfc.digital heads them, from the back.
_SQUAD = ("porter", "defens", "centro", "delanter")
_ROW_MAX = 4


def _squad_line(position: str) -> int:
    low = (position or "").lower()
    return next((i for i, key in enumerate(_SQUAD) if low.startswith(key)), len(_SQUAD))


def _chunks(players: list[Player]) -> list[list[Player]]:
    """Players split into as few rows as fit, as even as possible, the longer
    rows first."""
    if not players:
        return []
    n = -(-len(players) // _ROW_MAX)
    size, extra = divmod(len(players), n)
    rows, at = [], 0
    for i in range(n):
        take = size + (1 if i < extra else 0)
        rows.append(players[at:at + take])
        at += take
    return rows


def rows_by_number(players: list[Player]) -> list[list[Player]]:
    """A readable layout for an eleven with no formation. Players filed under a
    squad position go in that line; the rest fill rows by shirt number, low
    numbers at the back. Whoever is filed as goalkeeper stands in goal, else
    whoever wears the 1, the 13 or the 25, the numbers Spanish football keeps for
    its keepers; with none of those nobody is put there, because the source does
    not say who it was."""
    def number(p: Player) -> int:
        return int(p.number) if p.number.isdigit() else 99

    keeper = next((p for p in players if _squad_line(p.position) == 0), None)
    if keeper is None and not any(p.position for p in players):
        for n in ("1", "13", "25"):
            wearing = [p for p in players if p.number == n]
            if len(wearing) == 1:
                keeper = wearing[0]
                break
    rows = [[keeper]] if keeper is not None else []
    rest = [p for p in players if p is not keeper]
    if any(p.position for p in players):
        for line in range(1, len(_SQUAD) + 1):
            rows += _chunks([p for p in rest if _squad_line(p.position) == line])
    else:
        # A fuller front would read as a formation nobody reported: 3-4-3 and
        # 4-4-3 are only the two ways ten or eleven shirts sit evenly.
        rest.sort(key=number)
        sizes = (3, 4, 3) if len(rest) == 10 else (4, 4, 3) if len(rest) == 11 else ()
        if sizes:
            at = 0
            for n in sizes:
                rows.append(rest[at:at + n])
                at += n
        else:
            rows += _chunks(rest)
    return rows


def keeper_of(lineup: Lineup) -> Player | None:
    """The player standing in goal: alone in the first row. None when the source
    did not let anyone be put there."""
    return lineup.rows[0][0] if lineup.rows and len(lineup.rows[0]) == 1 else None


# ── the changes ──────────────────────────────────────────────────────────
@dataclass
class Change:
    """Everything that happened on the touchline in one minute, both sides
    together: the narrator tells it in one breath and the reel shows it on one
    card, where a scene per player would be a strobe."""
    minute: str
    subs: list[Sub] = field(default_factory=list)

    @property
    def names(self) -> list[str]:
        return [n for s in self.subs for n in (s.on, s.off) if n]


def changes(match: Match) -> list[Change]:
    """The substitutions grouped by minute, in the order they were reported."""
    out: list[Change] = []
    for s in match.subs:
        found = next((c for c in out if c.minute == s.minute), None)
        if found is None:
            found = Change(s.minute)
            out.append(found)
        found.subs.append(s)
    for c in out:                     # each side's changes together, home first
        c.subs.sort(key=lambda s: s.team != match.home)
    return out


_DIGIT_ES = {1: "uno", 2: "dos", 3: "tres", 4: "cuatro", 5: "cinco", 6: "seis"}


def formation_in_words(formation: str) -> str:
    """'4-2-3-1' -> 'cuatro dos tres uno', the way a commentator says it. In
    digits the voice reads '4-3' as a score, and so does the fact check."""
    return " ".join(_DIGIT_ES.get(d, str(d)) for d in formation_digits(formation))
