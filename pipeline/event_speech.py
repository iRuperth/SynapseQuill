"""
event_speech.py — the bookings and the changes, read out where they happened.

The narrator tells the goals, the penalties and the shots off the woodwork; the
bookings (card_speech) and the substitutions (change_speech) are written from
the data. This puts the two together: each sentence written here is slipped
into the checked script before the first sentence about a later minute — or
before the closing when nothing later is told — so the whole reel runs in the
order of play.

What the order of play is comes from the timeline (events_in_order), the same
one the scenes follow, so a booking that the provider places before a goal of
its own minute is told before that goal, and one it places after, after.

The stored narration stays the one the model wrote; what is added here is added
when the script is voiced.
"""

import re
from dataclasses import dataclass

from . import speech_text
from .card_speech import red_sentence, runs, yellow_sentence
from .change_speech import change_sentence, spoken_names
from .lineups import Change
from .match_monitor import Card, Match
from .scene_timeline import events_in_order, minute_key

# A minute as the narration states it: "al minuto 42", "en el 66", "al 90+2", "a
# los 12 minutos", "a los 66". A score ("pone el 0-2", "el 2 a 0"), a share ("el
# 66 %") or a count of something else ("a los 11 metros") is not one.
_MINUTE = re.compile(
    r"\b(?:minuto|al|el|del)\s+(\d{1,3})(?:\s*\+\s*(\d{1,2}))?"
    r"(?!\s*(?:[-–:]\s*\d|a\s+\d|%|por ciento))\b"
    r"|\ba\s+los\s+(\d{1,3})\b(?!\s*(?:[-–:]\s*\d|%|metros|puntos|años|goles|hombres|"
    r"jugadores|segundos))", re.IGNORECASE)
# How the closing that crowns the match opens: "Y termina 0-3…", "Final: …".
_CLOSING = re.compile(r"\b(?:termin|acab)\w*|\bpitido final\b|\bse cierra\b|\bfinal\b",
                      re.IGNORECASE)


def _said_minute(sentence: str) -> tuple[int, int] | None:
    """The latest minute a sentence states."""
    found = [(int(m.group(3)), 0) if m.group(3) else (int(m.group(1)), int(m.group(2) or 0))
             for m in _MINUTE.finditer(sentence)]
    return max(found, default=None)


@dataclass
class _Told:
    """One sentence written from the data, and where it belongs."""
    text: str
    when: tuple[int, int]
    # The narrator tells something of this same minute that happened AFTER it.
    before_play: bool = False
    teams: frozenset = frozenset()          # a change: whose it was


def _already_told(match: Match, sentences: list[str]) -> set[int]:
    """The bookings the script tells by itself, by id(card): a narrator that
    tells one anyway — out of habit, or in a language whose bookings are still
    its own — is not followed by the same card read out again."""
    from .scene_timeline import _CARD_WORDS, _hit, _name_keys, _tok
    told: set[int] = set()
    spoken = [[_tok(w) for w in s.split()] for s in sentences]
    for c in match.cards:
        keys = _name_keys(c.player)
        for toks in spoken:
            if any(t in _CARD_WORDS for t in toks) and keys and \
                    all(any(_hit(t, k) for t in toks if t) for k in keys):
                told.add(id(c))
                break
    return told


def _sentences(match: Match, cards: bool, changes: bool,
               skip: frozenset = frozenset(), yellows: bool = True) -> list[_Told]:
    """Every booking and change as the sentences that tell them, in order;
    `skip` are the bookings (by id) the script already tells, and without
    `yellows` only the sendings-off are told."""
    events = events_in_order(match)
    names = spoken_names(match)
    seed = speech_text.seed_of(match.fixture_id)
    turn = {"card": seed, "red": seed, "sub": seed + 1}
    out: list[_Told] = []

    def later_play(i: int, when: tuple[int, int]) -> bool:
        return any(kind in ("goal", "miss", "woodwork") and minute_key(ev.minute) == when
                   for kind, ev in events[i + 1:])

    def close(run: list[tuple[int, Card]]) -> None:
        at = 0
        for group in runs([c for _, c in run]):
            i = run[at + len(group) - 1][0]
            at += len(group)
            when = minute_key(group[-1].minute)
            if group[0].color == "Red":
                text = red_sentence(match, group[0], turn["red"])
                turn["red"] += 1
            else:
                text = yellow_sentence(group, turn["card"])
                turn["card"] += 1
            out.append(_Told(text, when, later_play(i, when)))
        run.clear()

    run: list[tuple[int, Card]] = []
    for i, (kind, ev) in enumerate(events):
        if kind == "card":
            if cards and id(ev) not in skip and (yellows or ev.color == "Red"):
                run.append((i, ev))
            continue
        if kind == "sub" and not changes:
            continue                    # not told: it does not break a run of cards
        close(run)
        if kind == "sub":
            c: Change = ev
            # A change filed at exactly 45 is the half-time one (see events_in_order).
            when = (45, 99) if str(c.minute) == "45" else minute_key(c.minute)
            teams = frozenset(s.team for s in c.subs)
            again = bool(out) and out[-1].teams == teams and len(teams) == 1 \
                and events[i - 1][0] == "sub"
            out.append(_Told(change_sentence(c, said=names, shape=turn["sub"], again=again),
                             when, later_play(i, when), teams))
            turn["sub"] += 1
    close(run)
    return out


def with_events(script: str, match: Match, *, cards: bool = True,
                changes: bool = True, yellows: bool = True) -> str:
    """The script with the bookings and the changes read out where they belong.
    `yellows=False` keeps the sendings-off and leaves the yellow cards to the
    screen: what a reel that runs long gives up before any word about a goal."""
    sentences, gaps = speech_text.split(script.strip())
    told = _sentences(match, cards, changes,
                      frozenset(_already_told(match, sentences)) if cards else frozenset(),
                      yellows)
    if not told:
        return script
    said = [_said_minute(s) for s in sentences]
    timed = [i for i, m in enumerate(said) if m is not None]
    # Past the last minute told: before the closing that crowns the match, or
    # before the question that ends it, or at the very end. A script with no
    # minute at all (a goalless draw has nothing for the narrator to time) takes
    # them all there.
    after = timed[-1] + 1 if timed else min(1, len(sentences))
    closing = next((i for i in range(after, len(sentences))
                    if _CLOSING.search(sentences[i]) or "¿" in sentences[i]), len(sentences))
    slots: dict[int, list[_Told]] = {}
    for t in told:
        at = next((i for i in timed
                   if said[i] > t.when or (t.before_play and said[i] == t.when)), closing)
        slots.setdefault(at, []).append(t)
    out = ""
    for i, (sentence, gap) in enumerate(zip(sentences, gaps, strict=True)):
        out += "".join(f"{t.text} " for t in slots.get(i, [])) + sentence + gap
    if slots.get(len(sentences)):
        out = out.rstrip() + " " + " ".join(t.text for t in slots[len(sentences)])
    return out
