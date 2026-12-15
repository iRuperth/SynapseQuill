"""
formations.py — every formation a side can be reported in: who plays where.

The providers number the eleven places of a formation, always the same way for
each one: in a 4-2-3-1 the 4 and the 8 are the double pivot, the 10 plays behind
the striker. That number is what puts a player on the pitch, ahead of the
position printed beside it, because when the two disagree it is the position
that is wrong: ESPN had Billy Gilmour at place 11 of Napoli's 3-5-1-1, its
holding midfielder, filed as "F".

Two groups below. The first has the places, and is every formation the feeds are
known to send: 21 of them seen in the match cache and checked there on 1330
elevens, the other three from the published numbering. The second is written in
other ways by other sources; its players are told apart by their positions, and
the entry only says how the lines are spread. A formation in neither still gets
drawn, from its digits.

A line is "<shape> <places, left to right as the side attacks>".
"""

import re

# Where each shirt of a line stands: metres from the middle of the pitch, and how
# far ahead of its line, in lines. A line is not a ruler: full backs stand ahead
# of their centre backs, wing backs of a line of five further still, the holding
# midfielder of three behind the other two, wingers a step behind their striker.
# The letter is the line it belongs to: Defence, Midfield, Attacking midfield
# ("en la mediapunta"), Forwards.
_SHAPES: dict[str, tuple[tuple[float, float], ...]] = {
    "D2": ((-12, 0), (12, 0)),
    "D3": ((-18, .05), (0, 0), (18, .05)),
    "D4": ((-26.5, .14), (-9, 0), (9, 0), (26.5, .14)),
    "D5": ((-28, .24), (-14, 0), (0, 0), (14, 0), (28, .24)),
    "M1": ((0, 0),),
    "M2": ((-11, 0), (11, 0)),                                # a double pivot
    "M2i": ((-16, 0), (16, 0)),                               # the sides of a diamond
    "M2w": ((-26, 0), (26, 0)),                               # on the touchlines
    "M3": ((-18, .06), (0, -.10), (18, .06)),                 # a pivot and two ahead
    "M3f": ((-21, 0), (0, 0), (21, 0)),                       # three level
    "M4": ((-27, .12), (-9.5, 0), (9.5, 0), (27, .12)),
    "M4w": ((-28, 0), (-9.5, 0), (9.5, 0), (28, 0)),          # wing backs outside
    "M5": ((-28, .12), (-14.5, 0), (0, 0), (14.5, 0), (28, .12)),
    "M5p": ((-28, .12), (-14.5, 0), (0, -.10), (14.5, 0), (28, .12)),
    "M6": ((-29, .12), (-17.5, 0), (-6, 0), (6, 0), (17.5, 0), (29, .12)),
    "A1": ((0, 0),),
    "A2": ((-12, 0), (12, 0)),                                # two inside
    "A2w": ((-23, 0), (23, 0)),                               # two wide
    "A3": ((-24, 0), (0, 0), (24, 0)),
    "F1": ((0, 0),),
    "F2": ((-11, 0), (11, 0)),
    "F3": ((-23, -.08), (0, 0), (23, -.08)),
    "F4": ((-26, -.08), (-9.5, 0), (9.5, 0), (26, -.08)),
    "F5": ((-28, -.08), (-14, 0), (0, 0), (14, 0), (28, -.08)),
}

_CATALOGUE = {
    # ── with the number of every place ──────────────────────────────────
    "442": "D4 3 6 5 2 / M4 11 8 4 7 / F2 9 10",
    "433": "D4 3 6 5 2 / M3 8 4 7 / F3 11 9 10",
    "4231": "D4 3 6 5 2 / M2 4 8 / A3 11 10 7 / F1 9",
    "4141": "D4 3 6 5 2 / M1 4 / M4 11 10 8 7 / F1 9",
    "451": "D4 3 6 5 2 / M5 11 8 10 4 7 / F1 9",
    "4411": "D4 3 6 5 2 / M4 11 8 4 7 / A1 10 / F1 9",
    "41212": "D4 3 6 5 2 / M1 4 / M2i 11 7 / A1 8 / F2 9 10",
    "4312": "D4 3 6 5 2 / M3 11 4 7 / A1 8 / F2 10 9",
    "4321": "D4 3 6 5 2 / M3 7 4 8 / A2 11 10 / F1 9",
    "4222": "D4 3 6 5 2 / M2 8 4 / A2w 11 7 / F2 9 10",
    "4132": "D4 3 6 5 2 / M1 4 / M3f 11 8 7 / F2 10 9",
    "424": "D4 3 6 5 2 / M2 8 4 / F4 11 10 9 7",
    "343": "D3 4 5 6 / M4w 3 8 7 2 / F3 11 9 10",
    "3421": "D3 4 5 6 / M4w 3 8 7 2 / A2 11 10 / F1 9",
    "3412": "D3 4 5 6 / M4w 3 8 7 2 / A1 9 / F2 11 10",
    "352": "D3 4 5 6 / M5 3 8 11 7 2 / F2 9 10",
    "3511": "D3 4 5 6 / M5p 3 8 11 7 2 / A1 10 / F1 9",
    "3142": "D3 6 4 5 / M1 8 / M4w 3 11 7 2 / F2 10 9",
    "3241": "D3 4 5 6 / M2 3 2 / M4w 11 8 7 10 / F1 9",
    "3331": "D3 4 5 6 / M3f 3 8 2 / A3 11 7 10 / F1 9",
    "31213": "D3 4 5 6 / M1 8 / M2i 3 2 / A1 7 / F3 11 9 10",
    "31312": "D3 4 5 6 / M1 7 / M3f 3 8 2 / A1 9 / F2 11 10",
    "532": "D5 3 4 5 6 2 / M3 11 8 7 / F2 9 10",
    "541": "D5 3 4 5 6 2 / M4 11 10 8 7 / F1 9",
    # ── only how the lines are spread ───────────────────────────────────
    "523": "D5 / M2 / F3",
    "5221": "D5 / M2 / A2w / F1",
    "5212": "D5 / M2 / A1 / F2",
    "5311": "D5 / M3 / A1 / F1",
    "5122": "D5 / M1 / M2i / F2",
    "5131": "D5 / M1 / A3 / F1",
    "4123": "D4 / M1 / M2i / F3",
    "4213": "D4 / M2 / A1 / F3",
    "41221": "D4 / M1 / M2i / A2w / F1",
    "42211": "D4 / M2 / M2w / A1 / F1",
    "42121": "D4 / M2 / A1 / A2w / F1",
    "41311": "D4 / M1 / M3f / A1 / F1",
    "41131": "D4 / M1 / M1 / A3 / F1",
    "4114": "D4 / M1 / A1 / F4",
    "460": "D4 / M6",
    "361": "D3 / M6 / F1",
    "334": "D3 / M3 / F4",
    "3313": "D3 / M3 / A1 / F3",
    "3322": "D3 / M3 / A2 / F2",
    "3232": "D3 / M2 / M3f / F2",
    "3223": "D3 / M2 / M2i / F3",
    "3214": "D3 / M2 / A1 / F4",
    "32221": "D3 / M2 / M2w / A2 / F1",
    "32122": "D3 / M2 / A1 / A2w / F2",
    "31222": "D3 / M1 / M2i / A2w / F2",
    "3151": "D3 / M1 / M5 / F1",
    "3133": "D3 / M1 / M3f / F3",
    "31411": "D3 / M1 / M4w / A1 / F1",
    "2323": "D2 / M3 / M2i / F3",
    "235": "D2 / M3 / F5",
}
# A diamond in midfield written with a letter: "3-4-3-d", as ESPN sends it.
_DIAMOND = {"343": "31213", "442": "41212"}

_WRITTEN = re.compile(r"\d+(?:\s*[-–.]\s*\d+)*")


def digits_of(formation: str) -> list[int]:
    """'4-2-3-1' -> [4, 2, 3, 1]; [] unless it adds up to ten outfield players.
    Also '4231', '4-2-4-0' (nobody in the last line) and '3-4-3-d'."""
    found = _WRITTEN.search(formation or "")
    digits = [int(d) for d in re.findall(r"\d+", found.group())] if found else []
    if len(digits) == 1:
        digits = [int(d) for d in str(digits[0])]
    digits = [d for d in digits if d]
    return digits if sum(digits) == 10 and len(digits) > 1 else []


def _entry(formation: str) -> list[list[str]]:
    """The catalogue's lines for a formation, each split into shape and places."""
    key = "".join(map(str, digits_of(formation)))
    if re.search(r"\d\W*(?:d\b|diamond|rombo)", formation or "", re.IGNORECASE):
        key = _DIAMOND.get(key, key)
    if key == "46":
        key = "460"
    return [line.split() for line in _CATALOGUE.get(key, "").split(" / ") if line]


def places_of(formation: str) -> list[list[int]]:
    """The numbered places of each outfield line, from the back and left to
    right; [] when the formation has none on record."""
    lines = _entry(formation)
    return [[int(p) for p in places] for _, *places in lines] if lines and lines[0][1:] else []


def _guess(n: int, i: int, last: int) -> str:
    """The shape of a line of a formation that is not in the catalogue."""
    letter = "D" if i == 0 else "F" if i == last else "M"
    return next(s for s in (f"{letter}{n}", f"M{n}", "M6") if s in _SHAPES)


def shapes_of(formation: str, sizes: list[int]) -> list[str]:
    """The shape of each outfield line, given how many players each one has."""
    shapes = [shape for shape, *_ in _entry(formation)]
    if [len(_SHAPES[s]) for s in shapes] == sizes:
        return shapes
    return [_guess(n, i, len(sizes) - 1) for i, n in enumerate(sizes)]


def spots(shape: str, n: int) -> list[tuple[float, float]]:
    """(metres from the middle, lines ahead) for the `n` players of a line."""
    known = _SHAPES[shape]
    if len(known) == n:
        return list(known)
    return [(-29 + 58 * i / (n - 1), 0.0) for i in range(n)]
