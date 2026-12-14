"""
goal_play.py — read ESPN's one-line goal description into the facts a goal
graphic can draw: which foot (or the head), where the shot came from, where it
went in, who assisted and how the move began.

ESPN (Opta) writes every goal in one fixed grammar:

    "Goal! Athletic Club 1, Real Madrid 0. Aymeric Laporte (Athletic Club) header
     from the centre of the box to the top right corner. Assisted by Alex
     Berenguer with a cross following a corner."
    "... Lamine Yamal (Barcelona) converts the penalty with a left footed shot to
     the bottom left corner."
    "... Razvan Marin (AEK Athens) from a free kick with a right footed shot to
     the top right corner."
    "Own Goal by Mahmoud Abunada, Qatar. Bosnia and Herzegovina 2, Qatar 0."

so a handful of patterns covers the whole cache (over 2,000 goals). Anything the
sentence does not state stays None and the graphic leaves it out. This module
never guesses, for the same reason the narrator may not: a diagram of a shot
from a place it was not taken is an invented fact in picture form.

Left and right are the SHOOTER's, facing the goal. The data bears that out — a
shot from the left side of the box ends in the "right corner", the far post,
more often than in the near one — and it is also the camera the diagram draws
from, so the two agree without any mirroring.
"""

import re
from dataclasses import dataclass

# Where the shot was taken, ESPN phrase -> zone key.
_ORIGINS = {
    "the centre of the box": "box_centre",
    "very close range": "close_range",
    "close range": "close_range",
    "outside the box": "outside_box",
    "the left side of the box": "box_left",
    "the right side of the box": "box_right",
    "the left side of the six yard box": "six_left",
    "the right side of the six yard box": "six_right",
    "the centre of the six yard box": "close_range",
    "a difficult angle on the left": "angle_left",
    "a difficult angle on the right": "angle_right",
    "more than 35 yards": "long_range",
    "long range on the left": "long_left",
    "long range on the right": "long_right",
    "a difficult angle and long range on the left": "long_left",
    "a difficult angle and long range on the right": "long_right",
}

# Where it went in, ESPN phrase -> placement key.
_PLACEMENTS = {
    "bottom left corner": "bottom_left",
    "bottom right corner": "bottom_right",
    "top left corner": "top_left",
    "top right corner": "top_right",
    "centre of the goal": "centre",
    "high centre of the goal": "high_centre",
}

_BODIES = {"right footed shot": "right", "left footed shot": "left",
           "header": "head"}

_SITUATIONS = {"corner": "corner", "fast break": "fast_break",
               "set piece situation": "set_piece"}

_ASSIST_TYPES = {"cross": "cross", "through ball": "through_ball",
                 "headed pass": "headed_pass", "long ball": "long_ball"}

_PLACEMENT_RE = "|".join(sorted(map(re.escape, _PLACEMENTS), key=len, reverse=True))
_ORIGIN_RE = "|".join(sorted(map(re.escape, _ORIGINS), key=len, reverse=True))
_SITUATION_RE = r"(?:\s+following a (corner|fast break|set piece situation))?"

_OPEN_PLAY = re.compile(
    r"\)\s+(right footed shot|left footed shot|header|with an attempt)\s+"
    rf"from\s+({_ORIGIN_RE})\s+to the\s+({_PLACEMENT_RE}){_SITUATION_RE}\s*\.",
    re.IGNORECASE)
_PENALTY = re.compile(
    r"converts the penalty with a (right|left) footed shot to the\s+"
    rf"({_PLACEMENT_RE})", re.IGNORECASE)
_FREE_KICK = re.compile(
    r"from a free kick with a (right|left) footed shot to the\s+"
    rf"({_PLACEMENT_RE})", re.IGNORECASE)
_ASSIST = re.compile(
    r"Assisted by\s+(.+?)(?:\s+with a (cross|through ball|headed pass|long ball))?"
    rf"{_SITUATION_RE}\s*\.", re.IGNORECASE)


@dataclass(frozen=True)
class GoalPlay:
    """What the description states about one goal. None = not stated."""
    body: str | None = None        # "right" | "left" | "head"
    origin: str | None = None      # a key of ORIGIN_ES, or "penalty" / "free_kick"
    placement: str | None = None   # a key of PLACEMENT_ES
    assist: str = ""
    assist_type: str = ""          # a key of ASSIST_TYPE_ES
    situation: str = ""            # a key of SITUATION_ES
    own_goal: bool = False

    @property
    def drawable(self) -> bool:
        """True when there is a shot to draw: a place it came from AND went to."""
        return bool(self.origin and self.placement)


def parse(description: str, kind: str = "") -> GoalPlay:
    """Read one ESPN goal sentence. Always returns a GoalPlay; an unknown or
    empty description gives one with nothing set, never a guess."""
    text = " ".join((description or "").split())
    if "own" in (kind or "").lower() or text.lower().startswith("own goal"):
        return GoalPlay(own_goal=True)

    body = origin = placement = None
    situation = ""
    if m := _PENALTY.search(text):
        body, origin = m.group(1).lower(), "penalty"
        placement = _PLACEMENTS[m.group(2).lower()]
    elif m := _FREE_KICK.search(text):
        # A direct free kick is always taken from outside the area: a foul that
        # earns one inside it is a penalty instead.
        body, origin = m.group(1).lower(), "free_kick"
        placement = _PLACEMENTS[m.group(2).lower()]
    elif m := _OPEN_PLAY.search(text):
        body = _BODIES.get(m.group(1).lower())
        origin = _ORIGINS[m.group(2).lower()]
        placement = _PLACEMENTS[m.group(3).lower()]
        situation = _SITUATIONS.get((m.group(4) or "").lower(), "")

    assist = assist_type = ""
    if m := _ASSIST.search(text):
        assist = m.group(1).strip()
        assist_type = _ASSIST_TYPES.get((m.group(2) or "").lower(), "")
        situation = situation or _SITUATIONS.get((m.group(3) or "").lower(), "")
    return GoalPlay(body=body, origin=origin, placement=placement, assist=assist,
                    assist_type=assist_type, situation=situation)


# ── On-screen Spanish ───────────────────────────────────────────────────
BODY_ES = {"right": "Con la derecha", "left": "Con la izquierda",
           "head": "De cabeza"}

ORIGIN_ES = {
    "box_centre": "Centro del área",
    "close_range": "A quemarropa",
    "outside_box": "Fuera del área",
    "box_left": "Izquierda del área",
    "box_right": "Derecha del área",
    "six_left": "Área pequeña",
    "six_right": "Área pequeña",
    "angle_left": "Ángulo difícil",
    "angle_right": "Ángulo difícil",
    # 35 yards is 32 m, so "more than 30 m" is true and reads naturally.
    "long_range": "A más de 30 metros",
    "long_left": "Desde lejos",
    "long_right": "Desde lejos",
    "penalty": "Penalti",
    "free_kick": "Tiro libre directo",
}

PLACEMENT_ES = {
    "bottom_left": "Abajo a la izquierda",
    "bottom_right": "Abajo a la derecha",
    "top_left": "Escuadra izquierda",
    "top_right": "Escuadra derecha",
    "centre": "Al centro",
    "high_centre": "Arriba, al centro",
}

SITUATION_ES = {"corner": "Tras córner", "fast_break": "Al contragolpe",
                "set_piece": "A balón parado"}

ASSIST_TYPE_ES = {"cross": "centro", "through_ball": "pase filtrado",
                  "headed_pass": "pase de cabeza", "long_ball": "pase largo"}


VOLLEY_ES = {"right": "Volea con la derecha", "left": "Volea con la izquierda"}


def chip_rows(play: GoalPlay, *, volley: bool = False) -> list[list[str]]:
    """The short facts shown under the diagram, two to a row so the longest
    pair still fits a phone's width: how and from where, then where to and how
    the move began. `volley` comes from the play-by-play's goal type, which the
    sentence itself does not carry."""
    body = (VOLLEY_ES.get(play.body or "") if volley else None) or BODY_ES.get(play.body or "")
    first = [body, ORIGIN_ES.get(play.origin or "")]
    second = [PLACEMENT_ES.get(play.placement or ""), SITUATION_ES.get(play.situation)]
    return [[c for c in row if c] for row in (first, second) if any(row)]


def assist_line(play: GoalPlay) -> str:
    """'Asistencia de Alex Berenguer (centro)', or '' when nobody assisted."""
    if not play.assist:
        return ""
    how = ASSIST_TYPE_ES.get(play.assist_type, "")
    return f"Asistencia de {play.assist}" + (f" ({how})" if how else "")
