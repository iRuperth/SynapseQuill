"""
opening_speech.py — the line a reel opens on.

"Resumen del partido entre el FC Cartagena y el Sevilla en el Estadio
Cartagonova, que ganó el Sevilla en los penaltis." Written here, not by the LLM:
asked for a hook, the model opened on "¡Qué duelo explosivo…!" or "¡Qué partidazo
de vértigo…!" — words about the match instead of the match — and the elevens had
to wait behind them. The opening says which match it is and where, and the
starting elevens follow it; the narrator begins at the first event.
"""

import re

from core import competitions

from .lineup_speech import _and, _of_team
from .match_monitor import Match

# Which kind of summary, said plainly. A big score earns the one adjective.
_KINDS = ("partido", "duelo", "encuentro")


def _the(team: str) -> str:
    """'Sevilla' -> 'el Sevilla', 'Real Sociedad' -> 'la Real Sociedad',
    'Spain' -> 'España'."""
    of = _of_team(team)
    return "el " + of[4:] if of.startswith("del ") else of[3:]


def _where(venue: str) -> str:
    """' en el Estadio Cartagonova', ' en El Maulí', ' en el estadio San Mamés'."""
    v = " ".join((venue or "").split())
    if not v:
        return ""
    if re.match(r"(?i)(?:el|la|los|las)\s", v):
        return f" en {v}"
    if re.search(r"(?i)\b(?:estadio|stadium|stadion|arena|park|coliseum|campo|camp)\b", v):
        return f" en el {v}"
    return f" en el estadio {v}"


def opening_line(match: Match, *, venue: bool = True) -> str:
    """One sentence: which match, where, and — when the score alone would read
    as a draw — how it was settled."""
    total = (match.home_goals or 0) + (match.away_goals or 0)
    kind = "partidazo" if total >= 5 else _KINDS[sum(map(ord, str(match.fixture_id))) % 3]
    # A club the channel says something about gets it beside its name: "entre
    # el Rōnin FC, el equipo de Ibai, y el CE La Romànica".
    notes = [competitions.club_note(t).get("said", "") for t in (match.home, match.away)]
    home, away = (f"{_the(t)}, {n}" if n else _the(t)
                  for t, n in zip((match.home, match.away), notes, strict=True))
    line = f"Resumen del {kind} entre {home}{',' if notes[0] else ''} {_and(away)} {away}"
    rest = _where(match.venue) if venue else ""
    if match.went_to_penalties and match.home_pens != match.away_pens:
        winner = match.home if match.home_pens > match.away_pens else match.away
        rest += f", que ganó {_the(winner)} en los penaltis"
    elif match.status == "PEN":
        rest += ", que se decidió en los penaltis"
    elif match.status == "AET":
        rest += ", que se decidió en la prórroga"
    if notes[1] and rest:
        line += "," if rest.startswith(" ") else ""
    return line + rest + "."


def with_opening(narration: str, match: Match, *, venue: bool = True) -> str:
    """The script with its opening line in front of it."""
    return f"{opening_line(match, venue=venue)}\n\n{narration.strip()}"
