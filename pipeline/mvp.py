"""
mvp.py — our man of the match, picked from the data and named at the close.

"Y nuestro MVP es Gabriel Jesus." No source hands the channel a man of the
match: ESPN rates nobody, neither Rōnin source does, LaLiga's own MVP is a vote
of the fans that no feed carries, and the sites that rate players forbid using
their ratings. So the pick is the channel's own — "nuestro" — made here from
what the data says. The voice only names him; the final card shows why (goals,
assists, a keeper's saves), so a viewer can argue with a number rather than
with an opinion.

The points: a goal 4, an assist 3, a save 1, a shot on target that did not go in
0.5, a keeper's clean sheet 1, winning 1 and losing -1; an own goal -3, a missed
penalty -2, a sending-off -4. The best must reach 4 — a goal, or its worth — and
be alone at the top. Level on points, the man with more goals, assists, saves
goes first, and then in a win the scorer of the winning goal — the one that put
his side ahead for good — so Zamora CF 0-3 Real Betis, three scorers of one goal
each, still has an MVP. A draw between two scorers alike in every number has
none, rather than one picked by a coin.

Goals are counted from the goal events, the same ones the reel shows; assists,
shots and saves come from ESPN's rosters (Match.player_stats), so for the Catalan
tiers the pick rests on the goals alone.

Like the opening and the changes, the sentence is written from the data and joins
the script only when it is voiced: the model is never asked about it, and what is
checked and stored is the narration it wrote.
"""

from dataclasses import dataclass

from .change_speech import _SENTENCE
from .match_monitor import Match
from .scene_timeline import _CTA_WORDS, _tok, minute_key
from .scoreline import credited_side, side_of

_POINTS = {"goal": 4.0, "assist": 3.0, "save": 1.0, "shot_on": 0.5, "clean_sheet": 1.0,
           "won": 1.0, "lost": -1.0, "own_goal": -3.0, "missed_pen": -2.0, "red": -4.0}
_ENOUGH = 4.0


@dataclass(frozen=True)
class Mvp:
    player: str
    team: str            # match.home or match.away
    goals: int = 0
    assists: int = 0
    saves: int = 0
    clean_sheet: bool = False


def mvp_of(match: Match) -> Mvp | None:
    """The man of the match, or None when the data names nobody clearly."""
    if match.home_goals is None or match.away_goals is None:
        return None
    tally: dict[str, dict] = {}

    def entry(player: str, team: str | None) -> dict:
        e = tally.setdefault(player, {"team": None, "goals": 0, "assists": 0, "shots_on": 0,
                                      "saves": 0, "clean_sheet": False, "minus": 0.0})
        e["team"] = e["team"] or team
        return e

    for g in match.goals:
        if not g.player:
            continue
        side = credited_side(match, g) or side_of(match, g.team)
        if "own" in (g.kind or "").lower():
            mine = None if side is None else match.away if side == match.home else match.home
            entry(g.player, mine)["minus"] += _POINTS["own_goal"]
        else:
            entry(g.player, side)["goals"] += 1
    for player, s in (match.player_stats or {}).items():
        e = entry(player, side_of(match, s.get("team", "")))
        e["assists"] = s.get("assists") or 0
        e["shots_on"] = s.get("shots_on") or 0
        if s.get("saves") is not None:           # ESPN counts saves for keepers only
            e["saves"] = s["saves"] or 0
            e["clean_sheet"] = s.get("conceded") == 0
    for c in match.cards:
        if c.color == "Red" and c.player:
            entry(c.player, side_of(match, c.team))["minus"] += _POINTS["red"]
    for p in match.missed_pens:
        if p.player:
            entry(p.player, side_of(match, p.team))["minus"] += _POINTS["missed_pen"]

    winner = match.winner
    decisive = _winning_goal_scorer(match)

    def points(e: dict) -> float:
        total = (_POINTS["goal"] * e["goals"] + _POINTS["assist"] * e["assists"]
                 + _POINTS["save"] * e["saves"]
                 + _POINTS["shot_on"] * max(0, e["shots_on"] - e["goals"])
                 + (_POINTS["clean_sheet"] if e["clean_sheet"] else 0.0) + e["minus"])
        if winner and e["team"]:
            total += _POINTS["won"] if e["team"] == winner else _POINTS["lost"]
        return total

    def rank(player: str, e: dict) -> tuple:
        return (round(points(e), 2), e["goals"], e["assists"], e["saves"],
                player == decisive)

    ranked = sorted(tally.items(), key=lambda kv: rank(*kv), reverse=True)
    if not ranked or ranked[0][1]["team"] is None or rank(*ranked[0])[0] < _ENOUGH:
        return None
    if len(ranked) > 1 and rank(*ranked[1]) == rank(*ranked[0]):
        return None
    player, e = ranked[0]
    best = Mvp(player=player, team=e["team"], goals=e["goals"], assists=e["assists"],
               saves=e["saves"], clean_sheet=e["clean_sheet"] and e["saves"] > 0)
    # Nothing for the card to show why (a pick made of shots and the result): nobody.
    return best if best.goals or best.assists or best.saves else None


def _winning_goal_scorer(match: Match) -> str | None:
    """Who put the winners ahead for good: their goal number (the losers' tally
    + 1). None for a draw, a shoot-out, or when the goals do not add up."""
    if match.went_to_penalties or match.is_draw or match.winner is None:
        return None
    lost = min(match.home_goals or 0, match.away_goals or 0)
    theirs = [g for g in sorted(match.goals, key=lambda g: minute_key(g.minute))
              if credited_side(match, g) == match.winner]
    if len(theirs) != max(match.home_goals or 0, match.away_goals or 0):
        return None
    goal = theirs[lost]
    return None if "own" in (goal.kind or "").lower() else goal.player


def why_shown(mvp: Mvp) -> list[str]:
    """What the card writes under the name: ['2 GOLES', '1 ASISTENCIA']."""
    parts = []
    if mvp.goals:
        parts.append(f"{mvp.goals} {'GOL' if mvp.goals == 1 else 'GOLES'}")
    if mvp.assists:
        parts.append(f"{mvp.assists} {'ASISTENCIA' if mvp.assists == 1 else 'ASISTENCIAS'}")
    if mvp.saves:
        parts.append(f"{mvp.saves} {'PARADA' if mvp.saves == 1 else 'PARADAS'}")
    if mvp.clean_sheet:
        parts.append("PORTERÍA A CERO")
    return parts


def mvp_sentence(match: Match) -> str:
    """'Y nuestro MVP es Gabriel Jesus.', or ''. Only his name: why is on the card."""
    mvp = mvp_of(match)
    return f"Y nuestro MVP es {mvp.player}." if mvp else ""


def _closing(sentence: str) -> bool:
    """The comment question or the call to action that ends a script."""
    return "?" in sentence or bool({_tok(w) for w in sentence.split()} & _CTA_WORDS)


def with_mvp(script: str, match: Match) -> str:
    """The script with the MVP said after the final word on the match, before
    the question and the call to action that close it."""
    said = mvp_sentence(match)
    if not said:
        return script
    parts = _SENTENCE.split(script.strip())
    sentences, gaps = parts[0::2], [*parts[1::2], ""]
    at = len(sentences)
    while at > 1 and _closing(sentences[at - 1]):
        at -= 1
    if at == 1 and _closing(sentences[0]):
        at = len(sentences)
    out = ""
    for i, (sentence, gap) in enumerate(zip(sentences, gaps, strict=True)):
        out += (said + " " if i == at else "") + sentence + gap
    return out if at < len(sentences) else f"{out.rstrip()} {said}"
