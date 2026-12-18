"""
change_speech.py — the substitutions, said out loud.

"Al 60, doble cambio en el Zaragoza: entran Edu Espiau por Hugo Pinilla y Rubén
Díez Adán por Jaime Tobajas." Written here and not by the LLM, like the elevens.
Given a choice of verbs, the model told a change backwards in each of three
narrations of one match — "Isaiah Navarro deja su sitio a Carlos Ramos Blanco",
then "cambia a Mauro Costa por Izan Yurrieta", both for the man coming on — and
the judge let every one through. Built from the data, "entra X por Y" can only
be the right way round, and twenty names cost the narrator no tokens.

Each minute's changes are one sentence, slipped into the checked script where
they happened (see event_speech). The narrator is told to leave them out, and
the stored narration stays the one the model wrote.

The players go by the name on their shirt, as in the elevens: "entra Rüdiger por
Tchouaméni" says what "entra Antonio Rüdiger por Aurélien Tchouaméni" does in
half the time, and a match has ten of these.
"""

from .lineup_speech import _of_team, said_name
from .lineups import Change
from .match_monitor import Match, Sub

# How many changes one side made in a minute, said the way a commentator does.
_HOW_MANY = {1: "cambio", 2: "doble cambio", 3: "triple cambio"}


def _in_team(team: str) -> str:
    """'Zaragoza' -> 'en el Zaragoza', 'Real Sociedad' -> 'en la Real Sociedad'."""
    of = _of_team(team)
    return "en el " + of[4:] if of.startswith("del ") else "en " + of[3:]


def _the_team(team: str) -> str:
    """'Zaragoza' -> 'el Zaragoza', 'Real Sociedad' -> 'la Real Sociedad'."""
    return _in_team(team)[3:]


def spoken_names(match: Match) -> dict[str, str]:
    """How each player of the two squads is called in a change: by the name on
    his shirt, as in the elevens ("entra Rüdiger por Tchouaméni"), which says the
    same in half the time. Two men of one squad who would be called alike keep
    their full names, and so does anybody no line-up lists."""
    said: dict[str, str] = {}
    for xi in (match.home_lineup, match.away_lineup):
        if xi is None:
            continue
        squad = [*xi.players, *xi.bench]
        short = {id(p): said_name(p, squad) for p in squad}
        for p in squad:
            alone = sum(short[id(q)] == short[id(p)] for q in squad) == 1
            said.setdefault(p.name, short[id(p)] if alone else p.name)
    return said


def _side(subs: list[Sub], said: dict[str, str]) -> str:
    """'entra X por Y' / 'entran X por Y y Z por W', an injury said with its man."""
    pairs = [f"{said.get(s.on, s.on)} por {said.get(s.off, s.off)}"
             + (", que se marcha lesionado" if s.injury else "") for s in subs]
    told = pairs[0] if len(pairs) == 1 else ", ".join(pairs[:-1]) + " y " + pairs[-1]
    return ("entra " if len(subs) == 1 else "entran ") + told


def change_sentence(c: Change, *, said: dict[str, str] | None = None, shape: int = 0,
                    again: bool = False) -> str:
    """One minute's changes as one sentence, home side first.

    `shape` picks one of four ways of leading into it, so a run of changes is
    not four sentences cut from one mould ("Al 77, cambio… Al 78, cambio… Al 79,
    cambio…"); `again` says the sentence right before this one was a change of
    the same side. Whatever the shape, the man coming on is the one after
    "entra", and the minute and a word for a change are in it: the reel finds
    the sentence by them."""
    said = said or {}
    sides: dict[str, list[Sub]] = {}
    for s in c.subs:
        sides.setdefault(s.team, []).append(s)
    m = c.minute
    if len(sides) > 1:
        told = "; ".join(f"{_in_team(team)} {_side(subs, said)}" for team, subs in sides.items())
        lead = (f"Al {m}, se mueven los dos banquillos", f"En el {m}, cambios en los dos equipos",
                f"Minuto {m}, se mueven los dos banquillos",
                f"En el {m}, se mueven los dos banquillos")[shape % 4]
        return f"{lead}: {told}."
    team, subs = next(iter(sides.items()))
    what = _HOW_MANY.get(len(subs), "cambios")
    who = _side(subs, said)
    if again and len(subs) == 1:
        return f"Y en el {m}, otro cambio {_in_team(team)}: {who}."
    return (f"Al {m}, {what} {_in_team(team)}: {who}.",
            f"En el {m}, {what} {_in_team(team)}: {who}.",
            f"Minuto {m}, mueve el banquillo {_the_team(team)}: {who}.",
            f"{what.capitalize()} {_in_team(team)} en el {m}: {who}.")[shape % 4]


def with_changes(script: str, match: Match) -> str:
    """The script with every minute's changes read out where they belong."""
    from .event_speech import with_events
    return with_events(script, match, cards=False)
