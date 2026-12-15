"""
lineup_speech.py — the starting elevens, said out loud.

"Este es el once del Espanyol: en la portería, Fortuño; en defensa, Hartman,
Drkusic y Riedel; ..." Written here and not by the LLM: it is twenty-two names
to be copied exactly, which a model can only get wrong — one left out, one
misspelt and the fact check throws the whole draft away — and which would cost
tokens on every regeneration. The narrator is told to leave the elevens alone,
and the passage is slipped into its verified script right before the first
thing that happens.

Names only, line by line, never shirt numbers: those are on the shirts. A side
whose formation nobody reported (the Catalan tiers) is said as a plain list,
because a line would claim a position the source does not give.

The reel follows the same words: scene_timeline finds this passage in the voice
and lights each shirt as its player is named.
"""

import re
import unicodedata

from .formations import shapes_of
from .lineups import _depth
from .match_monitor import Lineup, Match, Player
from .narrator import _TEAMS_ES, _team_es

# A piece of the passage and, when it is a name, whose.
Piece = tuple[str, Player | None]

_INITIALS = re.compile(r"^(?:\w\.\s*)+")
# Clubs a Spanish commentator calls "la": "el once de la Real Sociedad".
_FEMININE = re.compile(r"^(?:real sociedad|juventus|(?:as )?roma|lazio|fiorentina|atalanta|"
                       r"sampdoria|cultural|ponferradina|arandina|pe[nñ]a|penya|uni[oó]n|"
                       r"agrupaci[oó]n|gimn[aà]stica|escola|escuela)\b", re.IGNORECASE)
_WITH_ARTICLE = re.compile(r"^(?:las?|los|el)\s", re.IGNORECASE)


def _of_team(name: str) -> str:
    """'Espanyol' -> 'del Espanyol', 'Spain' -> 'de España', 'Real Sociedad' ->
    'de la Real Sociedad', 'Las Palmas' -> 'de Las Palmas'."""
    said = _team_es(name)
    if name in _TEAMS_ES or _WITH_ARTICLE.match(said):
        return f"de {said}"
    return f"de la {said}" if _FEMININE.match(said) else f"del {said}"


def said_name(player: Player, eleven: list[Player]) -> str:
    """How a player is named aloud: the short form under his shirt, except that
    an initial is never read out. "R. Fernández", there to tell two Fernández
    apart, is said in full when the source has the full name; "D. Ares", which
    is all the Catalan sites have, is said "Ares" unless another shares it."""
    label = player.label or player.name
    if not _INITIALS.match(label):
        return label
    if not _INITIALS.match(player.name):
        return player.name
    bare = _INITIALS.sub("", label)
    shared = sum(_INITIALS.sub("", p.label or p.name) == bare for p in eleven)
    return bare if shared == 1 else label.replace(".", "")


def _and(name: str) -> str:
    """"y", or "e" before an i sound: "Militão e Iñaki"."""
    first = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return "e" if re.match(r"h?i(?![aeou])", first) else "y"


def _listed(players: list[Player], eleven: list[Player], stop: str) -> list[Piece]:
    """"A, B y C" as pieces, the last one closed with `stop`."""
    names = [said_name(p, eleven) for p in players]
    out: list[Piece] = []
    for i, (name, p) in enumerate(zip(names, players, strict=True)):
        last = i == len(names) - 1
        if last and i:
            out.append((_and(name), None))
        out.append((name + (stop if last else "," if i < len(names) - 2 else ""), p))
    return out


_WHERE = {"G": "en la portería,", "D": "en defensa,", "M": "en el centro del campo,",
          "A": "en la mediapunta,", "F": "arriba,"}


def _lines(xi: Lineup) -> list[tuple[str, list[Player]]]:
    """The eleven by lines, as they are told: the rows of a formation belong to
    the defence, the midfield, the line behind the striker ("en la mediapunta")
    or the attack, and two rows of the same line are said together."""
    rows = xi.rows[1:]
    said: dict[str, list[Player]] = {"G": list(xi.rows[0]), "D": [], "M": [], "A": [], "F": []}
    for i, (row, shape) in enumerate(zip(rows, shapes_of(xi.formation, [len(r) for r in rows]),
                                         strict=True)):
        line = shape[0]
        # A formation that is not on record: its last midfield row plays behind
        # the striker when everyone in it is filed there.
        if line == "M" and 1 < i == len(rows) - 2 and all(_depth(p.position) >= 4 for p in row):
            line = "A"
        said[line] += row
    lines = [(where, said[line]) for line, where in _WHERE.items() if said[line]]
    where, who = lines[-1]
    return [*lines[:-1], (f"y {where}", who)]


def spoken_elevens(match: Match) -> list[tuple[Lineup, list[Piece]]]:
    """Each known eleven with the pieces of its sentence, home first."""
    out = []
    for xi in (match.home_lineup, match.away_lineup):
        if xi is None:
            continue
        opening = "Y este, el" if out else "Este es el once"
        pieces: list[Piece] = [(f"{opening} {_of_team(xi.team)}:", None)]
        if xi.formation:
            lines = _lines(xi)
            for i, (where, who) in enumerate(lines):
                pieces.append((where, None))
                pieces += _listed(who, xi.players, "." if i == len(lines) - 1 else ";")
        else:
            pieces += _listed(xi.players, xi.players, ".")
        out.append((xi, pieces))
    return out


def elevens_text(match: Match) -> str:
    """The whole passage, or '' when neither eleven is known."""
    return " ".join(text for _, pieces in spoken_elevens(match) for text, _ in pieces)


# The end of a sentence, but not the full stop of an initial ("G. Nolla").
_SENTENCE = re.compile(r"(?<=[.!?])(?<!\b\w\.)\s+")


def with_elevens(narration: str, match: Match) -> str:
    """The script with the elevens read out between its opening and the first
    thing that happens: before the first sentence that names anyone involved in
    an event, or a minute, and never before the opening line itself."""
    passage = elevens_text(match)
    if not passage:
        return narration
    from .scene_timeline import _hit, _name_keys, _names, _tok, events_in_order
    keys = {k for _, ev in events_in_order(match) for name in _names(ev)
            for k in _name_keys(name)}
    starts = [0, *(m.end() for m in _SENTENCE.finditer(narration.strip()))]
    text = narration.strip()
    at = starts[1] if len(starts) > 1 else len(text)
    for i in range(1, len(starts)):
        at = starts[i]
        sentence = text[at: starts[i + 1] if i + 1 < len(starts) else len(text)]
        toks = [_tok(w) for w in sentence.split()]
        if any(t.isdigit() or t.startswith("minuto") or any(_hit(t, k) for k in keys)
               for t in toks if t):
            break
    else:
        at = starts[1] if len(starts) > 1 else len(text)
    return f"{text[:at].rstrip()}\n\n{passage}\n\n{text[at:].lstrip()}".strip()
