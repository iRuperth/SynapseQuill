"""
change_speech.py — the substitutions, said out loud.

"Al 60, doble cambio en el Zaragoza: entran Edu Espiau por Hugo Pinilla y Rubén
Díez Adán por Jaime Tobajas." Written here and not by the LLM, like the elevens.
Given a choice of verbs, the model told a change backwards in each of three
narrations of one match — "Isaiah Navarro deja su sitio a Carlos Ramos Blanco",
then "cambia a Mauro Costa por Izan Yurrieta", both for the man coming on — and
the judge let every one through. Built from the data, "entra X por Y" can only
be the right way round, and twenty names cost the narrator no tokens.

Each minute's changes are one sentence, slipped into the checked script before
the first sentence about a later minute, or before the closing when nothing
later is told, so they land in the order they happened. The narrator is told
to leave them out, and the stored narration stays the one the model wrote.
"""

import re

from .lineup_speech import _of_team
from .lineups import Change, changes
from .match_monitor import Match, Sub
from .scene_timeline import minute_key

# How many changes one side made in a minute, said the way a commentator does.
_HOW_MANY = {1: "cambio", 2: "doble cambio", 3: "triple cambio"}


def _in_team(team: str) -> str:
    """'Zaragoza' -> 'en el Zaragoza', 'Real Sociedad' -> 'en la Real Sociedad'."""
    of = _of_team(team)
    return "en el " + of[4:] if of.startswith("del ") else "en " + of[3:]


def _side(subs: list[Sub]) -> str:
    """'entra X por Y' / 'entran X por Y y Z por W', an injury said with its man."""
    pairs = [f"{s.on} por {s.off}" + (", que se marcha lesionado" if s.injury else "")
             for s in subs]
    told = pairs[0] if len(pairs) == 1 else ", ".join(pairs[:-1]) + " y " + pairs[-1]
    return ("entra " if len(subs) == 1 else "entran ") + told


def change_sentence(c: Change) -> str:
    """One minute's changes as one sentence, home side first."""
    sides: dict[str, list[Sub]] = {}
    for s in c.subs:
        sides.setdefault(s.team, []).append(s)
    if len(sides) == 1:
        team, subs = next(iter(sides.items()))
        what = _HOW_MANY.get(len(subs), "cambios")
        return f"Al {c.minute}, {what} {_in_team(team)}: {_side(subs)}."
    told = "; ".join(f"{_in_team(team)} {_side(subs)}" for team, subs in sides.items())
    return f"Al {c.minute}, se mueven los dos banquillos: {told}."


# A sentence ends at . ! ? — but not at the full stop of an initial ("G. Nolla").
# The gap is kept, so the script's paragraphs survive.
_SENTENCE = re.compile(r"(?<=[.!?])(?<!\b\w\.)(\s+)")
# A minute as the narration states it: "al minuto 42", "en el 66", "al 90+2", "a
# los 12 minutos". A score ("pone el 0-2") or a share ("el 66 %") is not one.
_MINUTE = re.compile(
    r"\b(?:minuto|al|el|del)\s+(\d{1,3})(?:\s*\+\s*(\d{1,2}))?(?!\s*(?:[-–:]\s*\d|%|por ciento))\b"
    r"|\ba\s+los\s+(\d{1,3})\s+minutos\b", re.IGNORECASE)
# How the closing that crowns the match opens: "Y termina 0-3…", "Se acabó…".
_CLOSING = re.compile(r"\b(?:termin|acab)\w*|\bpitido final\b|\bse cierra\b", re.IGNORECASE)


def _said_minute(sentence: str) -> tuple[int, int] | None:
    m = _MINUTE.search(sentence)
    if m is None:
        return None
    if m.group(3):
        return int(m.group(3)), 0
    return int(m.group(1)), int(m.group(2) or 0)


def with_changes(script: str, match: Match) -> str:
    """The script with every minute's changes read out where they belong."""
    told = changes(match)
    if not told:
        return script
    parts = _SENTENCE.split(script.strip())
    sentences, gaps = parts[0::2], [*parts[1::2], ""]
    said = [_said_minute(s) for s in sentences]
    timed = [i for i, m in enumerate(said) if m is not None]
    if not timed:
        return script
    last = timed[-1]
    # Past the last minute told: before the closing that crowns the match, or
    # before the call to action, or at the very end.
    closing = next((i for i in range(last + 1, len(sentences))
                    if _CLOSING.search(sentences[i]) or "¿" in sentences[i]), len(sentences))
    slots: dict[int, list[str]] = {}
    for c in told:
        # A change filed at exactly 45 is the half-time one (see events_in_order).
        when = (45, 99) if str(c.minute) == "45" else minute_key(c.minute)
        at = next((i for i in timed if said[i] > when), closing)
        slots.setdefault(at, []).append(change_sentence(c))
    out = ""
    for i, (sentence, gap) in enumerate(zip(sentences, gaps, strict=True)):
        out += "".join(f"{s} " for s in slots.get(i, [])) + sentence + gap
    if slots.get(len(sentences)):
        out += " " + " ".join(slots[len(sentences)])
    return out
