"""
scene_timeline.py — decide WHEN each scene of a match reel is on screen, from
the narration's own word timings.

A reel is a sequence of scenes: a hook with the result, one scene per goal and
per card, a final-whistle scene with the stats, and a closing call to action.
They must change when the VOICE gets there. A goal card that lands ten seconds
before the narrator reaches the goal, or long after he has moved on, is worse
than no card at all, and the old single screen revealed its rows at even
fractions of the clip for exactly that reason: it had no idea where the voice
was.

The narration is generated, so where each event falls is only known from the
TTS cues. The narrator walks the events in a fixed order (narrator._facts_block
sorts them by minute) and names the player of each, so every event is anchored
on a mention of its player — chosen by a small alignment rather than by "first
mention", because the first mention is often the wrong one: the intro may name
the star, and an assist names the next scorer before he scores. A mention near
a goal word scores higher for a goal, near a card word for a card, and one right
after "asistencia de" scores lower. Events the voice never names are spaced
evenly between their neighbours, so a missed match costs precision, never order.
"""

import re
import unicodedata
from dataclasses import dataclass

from .match_monitor import Card, Goal, Match
from .scoreline import running_scores


@dataclass
class Scene:
    kind: str                                 # hook | goal | card | final | outro
    start: float
    end: float
    event: Goal | Card | None = None
    impact: float | None = None               # goal: ball in the net; red card: shown
    score_before: tuple[int, int] | None = None   # scorebug before the impact
    score_after: tuple[int, int] | None = None    # ... and from the impact on
    pass_at: float | None = None              # goal: when the voice names the assister


# Shortest time each kind of scene stays up: long enough to read, short enough
# that a busy match still fits. Scaled down together when a reel is too short.
_MIN = {"hook": 2.2, "goal": 2.0, "card": 1.6, "final": 3.0, "outro": 3.0}

# The scene appears this long before the player's name is spoken, so the graphic
# and the voice arrive together rather than the graphic trailing.
_PRE_ROLL = 0.25

# Particles never used on their own to name a player.
_PARTICLES = {"de", "da", "do", "dos", "das", "del", "la", "le", "las", "los",
              "van", "von", "der", "den", "di", "du", "el", "al", "bin", "ibn",
              "y", "e", "jr", "junior", "filho", "neto"}

_GOAL_WORDS = {"marca", "marco", "anota", "anoto", "clava", "clavo", "define",
               "definio", "red", "redes", "penal", "penalti", "penalty",
               "autogol", "propia", "empata", "empato", "adelanta", "adelanto",
               "firma", "firmo", "remata", "fusila", "fondo"}
_SHOUT = re.compile(r"^(auto)?go+l(azo|azos|es)?$")
_CARD_WORDS = {"amarilla", "amarillas", "amarillo", "roja", "rojas", "tarjeta",
               "tarjetas", "cartulina", "cartulinas", "amonestado", "amonestada",
               "amonesta", "amonestacion", "expulsado", "expulsada", "expulsion",
               "duchas", "doble"}
_ASSIST_CUES = {"asistencia", "asistencias", "servido", "servida", "habilitado",
                "habilitada", "pase", "centro", "envio", "peinazo", "filtrado",
                "dejada", "regalo"}
_FINAL_WORDS = {"termina", "termino", "terminado", "finaliza", "finalizo",
                "acaba", "acabo", "concluye", "concluyo", "pitido", "pitazo",
                "silbatazo", "final"}
# The word a sending-off lands on: "roja directa para…", "¡expulsado!".
_RED_WORDS = {"roja", "rojas", "expulsado", "expulsada", "expulsion", "expulsa",
              "calle", "duchas", "segunda"}
_CTA_WORDS = {"siguenos", "suscribete", "suscribanse", "like", "comentarios",
              "comentario", "comenta", "comenten", "dejanoslo", "dejanos",
              "cuentanos", "cuentenos"}


def _tok(text: str) -> str:
    """'¡Yamal!' -> 'yamal'; accents and punctuation folded away."""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", folded.lower())


def _name_keys(name: str) -> list[str]:
    toks = [_tok(p) for p in re.split(r"[\s\-]+", name or "")]
    keys = [t for t in toks if len(t) >= 3 and t not in _PARTICLES]
    return keys or [t for t in toks if t]


def _hit(tok: str, key: str) -> bool:
    if tok == key:
        return True
    return min(len(tok), len(key)) >= 5 and (tok.startswith(key) or key.startswith(tok))


def _is_goal_word(tok: str) -> bool:
    return bool(_SHOUT.match(tok)) or tok in _GOAL_WORDS


def minute_num(minute: str) -> int:
    """'23' -> 23, '90+4' -> 90, ESPN's older "45'+2" -> 45; unknown -> 999."""
    try:
        return int(str(minute).replace("'", "").split("+")[0])
    except ValueError:
        return 999


def events_in_order(match: Match) -> list[tuple[str, Goal | Card]]:
    """Goals and cards in the order the narrator is given them (and so narrates
    them): goals first, then cards, stably sorted by minute."""
    events: list[tuple[str, Goal | Card]] = [("goal", g) for g in match.goals]
    events += [("card", c) for c in sorted(match.cards, key=lambda c: minute_num(c.minute))]
    events.sort(key=lambda e: minute_num(e[1].minute))
    return events


def _align(events, toks: list[str]) -> list[int | None]:
    """Word index anchoring each event, or None. Picks strictly increasing
    positions maximising the summed mention scores (a tiny DP: a few events and
    a few mentions each)."""
    cands = []
    for kind, ev in events:
        keys = _name_keys(ev.player)
        minute = str(minute_num(ev.minute))
        found = []
        for i, tk in enumerate(toks):
            if not tk or not any(_hit(tk, k) for k in keys):
                continue
            score = 1.0
            window = toks[max(0, i - 4): i + 11]
            # A goal's shout can close a long sentence ("Arda Güler, de zurda,
            # dispara desde fuera del área …, y el marcador se dispara a 3-0,
            # ¡GOOOL!"), so the shout is looked for further ahead than the
            # goal verbs are.
            if kind == "goal" and (any(_is_goal_word(w) for w in window)
                                   or any(_SHOUT.match(w) for w in toks[i:i + 35])):
                score += 1.0
            if kind == "card" and any(w in _CARD_WORDS for w in window):
                score += 1.0
            if minute in toks[max(0, i - 10): i + 7]:
                score += 0.5
            # "tras la asistencia de Arda Güler" is Güler setting up someone
            # else's goal, not scoring his own — it once anchored his goal there
            # and played its animation eleven seconds early.
            if any(w in _ASSIST_CUES for w in toks[max(0, i - 4): i]):
                score -= 1.6
            if score > 0:
                found.append((i, score))
        cands.append(found)

    states: dict[int, tuple[float, tuple]] = {-1: (0.0, ())}
    for e, found in enumerate(cands):
        nxt = dict(states)                      # skipping this event is allowed
        for last, (total, picks) in states.items():
            for pos, score in found:
                if pos <= last:
                    continue
                cand = (total + score, picks + ((e, pos),))
                if pos not in nxt or cand[0] > nxt[pos][0]:
                    nxt[pos] = cand
        states = nxt
    _, picks = max(states.values(), key=lambda v: v[0])
    out: list[int | None] = [None] * len(events)
    for e, pos in picks:
        out[e] = pos
    return out


def _first(toks: list[str], words: set[str], after: int) -> int | None:
    for i in range(max(after, 0), len(toks)):
        if toks[i] in words:
            return i
    return None


def _sentence_start(words: list[dict], pos: int) -> int:
    """Index of the first word of the sentence holding word `pos`."""
    i = pos - 1
    while i >= 0 and not words[i]["text"].rstrip("»”\"')").endswith((".", "!", "?")):
        i -= 1
    return i + 1


def _cta_start(words: list[dict], j: int) -> int:
    """Index of the word that opens the call to action whose keyword is word j:
    the comment question just before it when there is one ('¿Qué les pareció la
    remontada? ¡Déjanoslo saber...'), else the sentence holding the keyword.

    Found word by word, because the TTS does not keep sentences apart: Edge
    handed back the stats line and the question as ONE cue, and starting the
    closing scene at that cue put it over the stats it was meant to follow."""
    def ends(i: int) -> bool:
        return words[i]["text"].rstrip("\"'»”)").endswith((".", "!", "?"))

    k = j - 1
    while k >= max(0, j - 12) and not words[k]["text"].rstrip("!¡").endswith("?"):
        k -= 1
    stop = k if k >= max(0, j - 12) else j
    i = stop - 1
    while i >= max(0, stop - 25) and not ends(i):
        i -= 1
    return i + 1


def _settle(kinds: list[str], wanted: list[float], total: float) -> list[float]:
    """Turn wanted start times into real ones: the first scene starts at 0, each
    lasts at least its minimum, the last one still fits before `total`.

    The minimums push FORWARD (no scene is cut short by the next), but pulling
    back to fit the end only guarantees 1.2 s each: when the close runs out of
    room it is the final card and the call to action that get shorter, never a
    goal that is moved to before the voice has reached it."""
    mins = [_MIN[k] for k in kinds]
    if sum(mins) > total:                       # a very short reel: shrink all
        mins = [m * total / sum(mins) for m in mins]
    floor = [min(m, 1.2) for m in mins]
    starts = [0.0] + list(wanted[1:])
    for i in range(1, len(starts)):             # forward: nothing too short
        starts[i] = max(starts[i], starts[i - 1] + mins[i - 1])
    limit = total
    for i in range(len(starts) - 1, 0, -1):     # backward: everything fits
        starts[i] = min(starts[i], limit - floor[i])
        limit = starts[i]
    return starts


def build(match: Match, subtitles: list[dict], total: float, *,
          lead: float = 0.0) -> list[Scene]:
    """The scenes of a match reel, in order, covering 0..total seconds.

    `subtitles` are the narration's sentence cues (start/end in seconds of the
    voice track) and `lead` is how much silence precedes the voice in the video.
    """
    from .voice_generator import word_cues

    words = word_cues(subtitles)
    toks = [_tok(w["text"]) for w in words]
    times = [w["start"] + lead for w in words]
    events = events_in_order(match)
    picks = _align(events, toks)
    scores = running_scores(match, events)

    # Where the narration closes: the final-score line, then the call to action.
    # Searched only after the last anchored event (or, with none, past the first
    # third, where an intro saying "final" would otherwise be taken for it).
    anchored = [p for p in picks if p is not None]
    after = anchored[-1] + 1 if anchored else len(toks) // 3
    final_i = _first(toks, _FINAL_WORDS, after)
    if final_i is None:
        final_i = _first(toks, {"posesion"}, after)
    cta_i = _first(toks, _CTA_WORDS, (final_i if final_i is not None else after) + 1)
    t_final = times[final_i] - _PRE_ROLL if final_i is not None else None
    t_cta = times[_cta_start(words, cta_i)] - _PRE_ROLL if cta_i is not None else None
    if t_cta is None:
        t_cta = total - 6.0
    if t_final is None or t_final >= t_cta:
        last = max((times[p] for p in anchored), default=total * 0.3)
        t_final = max(last + 4.0, total * 0.72) if anchored else total * 0.6
        t_final = min(t_final, t_cta - _MIN["final"])

    # Event anchors: the player's mention, pulled earlier for a goal whose shout
    # comes BEFORE the name ('¡GOOOL de Laporte!') so the ball lands on the shout.
    wanted: list[float | None] = []
    impacts: list[float | None] = []
    passes: list[float | None] = []
    for e, ((kind, ev), pos) in enumerate(zip(events, picks, strict=True)):
        if pos is None:
            wanted.append(None)
            impacts.append(None)
            passes.append(None)
            continue
        t = times[pos] - _PRE_ROLL
        # The narrator sets a moment up before naming its player — "en el 57,
        # Pedri la pone y Gerard Martín…" — so the scene opens on the minute or
        # on the assister when either is said just before, and the drawn pass
        # plays while the voice describes it.
        prev = max((p for p in picks[:e] if p is not None), default=-1)
        assist_keys: list[str] = []
        if kind == "goal":
            from .goal_play import parse
            assist_keys = [k for k in _name_keys(parse(ev.description, ev.kind).assist) if k]
        lead_keys = [str(minute_num(ev.minute)), *assist_keys]
        # Only within the event's own sentence: the sentence before may name
        # the same player for something else — the victim of a foul, say.
        floor = max(prev + 1, pos - 14, _sentence_start(words, pos))
        early = [j for j in range(floor, pos)
                 if any(_hit(toks[j], k) for k in lead_keys if k)]
        if early:
            t = min(t, times[early[0]] - _PRE_ROLL)
        impact = None
        if kind == "goal":
            back = [j for j in range(max(0, pos - 5), pos) if _SHOUT.match(toks[j])]
            if back:
                impact = times[back[-1]]
                t = min(t, impact - 1.0)
            else:
                # Up to the next GOAL's anchor: a card named in between does
                # not end this goal's sentence.
                nxt = next((p for k, p in enumerate(picks[e + 1:], e + 1)
                            if p is not None and events[k][0] == "goal"), len(toks))
                shouts = [j for j in range(pos, min(nxt, pos + 40)) if _SHOUT.match(toks[j])]
                # The shout itself — "¡GOOOL!", in capitals or with its "!" —
                # over a "gol" said in passing ("el gol se valida").
                loud = [j for j in shouts if words[j]["text"].isupper() or "!" in words[j]["text"]]
                ahead = loud or shouts or \
                    [j for j in range(pos + 1, min(nxt, pos + 40)) if toks[j] in _GOAL_WORDS]
                if ahead:
                    impact = times[ahead[0]]
        if kind == "card" and ev.color == "Red":
            nxt = next((p for p in picks[e + 1:] if p is not None), len(toks))
            said = [j for j in range(max(prev + 1, pos - 10), min(nxt, pos + 12))
                    if toks[j] in _RED_WORDS]
            if said:
                impact = times[said[0]]
        # When the assister is named, before or after the scorer, so the drawn
        # pass can leave his foot as the voice says it.
        pass_at = None
        if assist_keys:
            limit = impact if impact is not None else times[pos] + 6.0
            for j in range(floor, len(toks)):
                if times[j] > limit:
                    break
                if any(_hit(toks[j], k) for k in assist_keys):
                    pass_at = times[j]
                    break
        wanted.append(t)
        impacts.append(impact)
        passes.append(pass_at)

    # Unnamed events are spread evenly between the neighbours that were found.
    lo, hi = _MIN["hook"], t_final
    known = [(i, t) for i, t in enumerate(wanted) if t is not None]
    for i, t in enumerate(wanted):
        if t is not None:
            continue
        prev = max(((j, v) for j, v in known if j < i), default=(-1, lo))
        nxt = min(((j, v) for j, v in known if j > i), default=(len(wanted), hi))
        frac = (i - prev[0]) / (nxt[0] - prev[0])
        wanted[i] = prev[1] + (nxt[1] - prev[1]) * frac

    kinds = ["hook"] + [k for k, _ in events] + ["final", "outro"]
    starts = _settle(kinds, [0.0, *wanted, t_final, t_cta], total)
    ends = starts[1:] + [total]

    scenes = []
    for i, kind in enumerate(kinds):
        scene = Scene(kind=kind, start=starts[i], end=ends[i])
        if 0 < i <= len(events):
            e = i - 1
            scene.event = events[e][1]
            if scores is not None:
                scene.score_before, scene.score_after = scores[e]
            if kind == "goal":
                dur = scene.end - scene.start
                hit = impacts[e]
                if hit is None or not (scene.start + 0.7 <= hit <= scene.end - 0.25):
                    hit = scene.start + min(1.4, 0.45 * dur)
                scene.impact = max(scene.start + min(0.7, dur * 0.4), hit)
                if passes[e] is not None and scene.start <= passes[e] < scene.impact:
                    scene.pass_at = passes[e]
            elif kind == "card" and scene.event.color == "Red":
                # The red lands on "roja"/"expulsado", like a goal on its shout.
                dur = scene.end - scene.start
                hit = impacts[e]
                if hit is None or not (scene.start + 0.4 <= hit <= scene.end - 0.3):
                    hit = scene.start + min(0.5, 0.4 * dur)
                scene.impact = hit
        scenes.append(scene)
    return scenes
