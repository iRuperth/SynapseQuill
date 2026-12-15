"""
lineups.py — turn a provider's list of starters into rows on a pitch, and the
substitutions into the changes the narrator tells one by one.

Two kinds of source, and they must not be drawn as if they were the same:

    ESPN            the formation ("4-2-3-1") and every starter's numbered place
                    in it, which formations.py turns into a spot on the pitch. The
                    rows are the real ones: checked on the 1330 elevens in the
                    match cache, all with eleven starters, a shirt number and a
                    place in the formation.
    the Catalan     eleven names and shirt numbers. roninfc.digital also files
    tiers           Rōnin's own players under their squad position (Portería,
                    Defensa, ...), the rivals' under nothing at all. There is no
                    formation to report, so `formation` stays empty, the rows are
                    only a readable layout, and the video says so.

Pure functions over the dataclasses; nothing here fetches anything.
"""

from dataclasses import dataclass, field

from .formations import digits_of, places_of
from .match_monitor import Lineup, Match, Player, Sub

# ESPN position -> how far up the pitch it plays. Only the ORDER matters: the
# formation's own digits decide where one row ends and the next begins, which is
# why "LM" can be half of a double pivot in a 4-2-3-1 and a winger in a 4-4-2.
_DEPTH = {"G": 0.0, "D": 1.0, "CD": 1.0, "LB": 1.0, "RB": 1.0, "LWB": 1.2, "RWB": 1.2,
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


def formation_label(formation: str) -> str:
    """'4-4-2' -> '1-4-4-2': written with the goalkeeper, as the channel does. An
    empty last line is dropped ("4-2-4-0") unless it is the point of the name
    ("4-6-0", a side with no striker)."""
    digits = digits_of(formation)
    if len(digits) == 2:
        digits = [*digits, 0]
    return "-".join(str(d) for d in (1, *digits)) if digits else ""


def rows_by_formation(players: list[Player], formation: str) -> list[list[Player]] | None:
    """The eleven in the rows of their formation, or None when the data does not
    add up to one (not eleven players, no goalkeeper, digits that are not ten).

    By the numbered place of each player when the formation has them on record:
    it is right where the printed position is not. By position otherwise."""
    digits = digits_of(formation)
    if not digits or len(players) != 11:
        return None
    by_place = {p.place: p for p in players}
    places = places_of(formation)
    if places and set(by_place) == set(range(1, 12)):
        return [[by_place[1]], *([by_place[n] for n in line] for line in places)]
    keepers = [p for p in players if p.position == "G"]
    if len(keepers) != 1:
        return None
    outfield = sorted((p for p in players if p.position != "G"),
                      key=lambda p: _depth(p.position))
    rows, at = [keepers], 0
    for n in digits:
        rows.append(sorted(outfield[at:at + n], key=lambda p: _across(p.position)))
        at += n
    return rows


def formation_from(players: list[Player]) -> str:
    """The formation that the positions themselves add up to ("4-4-2"), for an
    eleven that came without one; "" when they do not make a believable side."""
    line = [1 if 1 <= d < 2 else 2 if d < 5 else 3
            for d in (_DEPTH.get(p.position.split("-")[0], 0.0) for p in players) if d]
    back, middle, front = (line.count(n) for n in (1, 2, 3))
    if back + middle + front != 10 or not (3 <= back <= 5 and 2 <= middle <= 6 and front <= 4):
        return ""
    return f"{back}-{middle}-{front}"


def sides_known(lineup: Lineup) -> bool:
    """Whether left and right are the source's and not just the order it listed
    them in: a league covered from afar files four defenders as plain "D"."""
    return bool(lineup.formation) and (
        all(p.place for p in lineup.players)
        or all(len({p.position for p in row}) == len(row) for row in lineup.rows))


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
