"""
scene_timeline.py — decide WHEN each scene of a match reel is on screen, from
the narration's own word timings.

A reel is a sequence of scenes: a hook with the result, both starting elevens,
one scene per goal, per card, per missed penalty and per minute with changes, a
final-whistle scene with the stats, and a closing call to action.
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
from dataclasses import dataclass, field

from .lineups import Change, changes
from .match_monitor import Card, Goal, Lineup, Match, MissedPenalty, Woodwork
from .scoreline import running_scores


@dataclass
class Scene:
    kind: str          # hook | lineup | goal | card | miss | woodwork | sub | shootout
    #                    | final | outro
    start: float
    end: float
    event: Goal | Card | MissedPenalty | Woodwork | Change | None = None
    impact: float | None = None               # goal: ball in the net; red card:
    #                                           shown; miss: saved, or off target
    score_before: tuple[int, int] | None = None   # scorebug before the impact
    score_after: tuple[int, int] | None = None    # ... and from the impact on
    pass_at: float | None = None              # goal: when the voice names the assister
    lineup: Lineup | None = None              # lineup: whose eleven it shows
    # lineup: when the voice names each of its players, in the order of
    # Lineup.players; empty when the elevens are shown and not read out.
    named: list[float | None] = field(default_factory=list)
    mvp_at: float | None = None               # final: when the voice names the MVP


# Shortest time each kind of scene stays up: long enough to read, short enough
# that a busy match still fits. Scaled down together when a reel is too short.
_MIN = {"hook": 2.2, "lineup": 1.5, "goal": 2.0, "card": 1.6, "miss": 2.0, "woodwork": 2.2,
        "sub": 1.4, "shootout": 4.0, "final": 3.0, "outro": 3.0}
# What each eleven gets when the opening leaves room for it, and what a change
# the voice skipped gets on screen, after the goal before it has had its own.
_LINEUP_GOOD = 2.6
_UNSAID_SUB, _AFTER_EVENT = 1.8, 4.5
# ... and never before the moment that event turns on (a goal's shout, the word
# that says a penalty was missed or a red shown) has been on screen this long.
_AFTER_IMPACT = 1.2
# The final card with the statistics on it. The voice no longer reads them out,
# so nothing else holds the card while they are read.
_FINAL_WITH_STATS = 5.0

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
_SUB_WORDS = {"cambio", "cambios", "entra", "entran", "entro", "entraron", "ingresa",
              "ingresan", "sale", "salen", "salio", "sustituye", "sustituyen",
              "sustituyo", "sustitucion", "sustituciones", "sustituido", "releva",
              "relevo", "relevos", "reemplaza", "reemplazo", "refresco", "refresca",
              "banquillo", "retira", "marcha", "lugar", "sitio"}
# How a missed penalty is told: "se la para", "al palo", "la manda fuera".
_MISS_WORDS = {"falla", "fallo", "fallado", "parada", "paradon", "detiene",
               "detuvo", "ataja", "atajo", "atajada", "palo", "poste", "larguero",
               "travesano", "madera", "fuera", "arriba", "alto", "alta", "nubes",
               "desvia", "desperdicia", "perdona", "erra", "yerra", "marra"}
_PEN_WORDS = {"penal", "penalti", "penalty", "once", "lanzamiento"}
# The word a shot off the woodwork lands on: "¡al larguero!", "se estrella en el palo".
_WOOD_WORDS = {"larguero", "travesano", "palo", "poste", "madera", "cruceta", "repele"}
# Where a shoot-out starts being told: "En la tanda de penaltis…".
_SHOOTOUT_WORDS = {"tanda", "penaltis", "penales", "penalties"}
_FINAL_WORDS = {"termina", "termino", "terminado", "finaliza", "finalizo",
                "acaba", "acabo", "concluye", "concluyo", "pitido", "pitazo",
                "silbatazo", "final"}
# The word a sending-off lands on: "roja directa para…", "¡expulsado!".
_RED_WORDS = {"roja", "rojas", "expulsado", "expulsada", "expulsion", "expulsa",
              "calle", "duchas", "segunda"}
_CTA_WORDS = {"siguenos", "suscribete", "suscribanse", "like", "comentarios",
              "comentario", "comenta", "comenten", "dejanoslo", "dejanos",
              "cuentanos", "cuentenos"}


def soft_cut(before: Scene, after: Scene) -> bool:
    """Whether one scene gives way to the next quietly: a change after a change,
    a booking after a booking. Six changes in a row were six gold sweeps and six
    whooshes in twenty seconds; the sweep is kept for when the reel moves on to
    something else."""
    if before.kind != after.kind or before.kind not in ("sub", "card"):
        return False
    return before.kind == "sub" or "Red" not in (before.event.color, after.event.color)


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


def minute_key(minute: str) -> tuple[int, int]:
    """'90+4' -> (90, 4), so stoppage time is in order too; '23' -> (23, 0)."""
    base, _, extra = str(minute).replace("'", "").partition("+")
    return minute_num(base), int(extra) if extra.strip().isdigit() else 0


def events_in_order(match: Match) -> list[tuple[str, Goal | Card | MissedPenalty | Woodwork
                                                | Change]]:
    """Goals, cards, missed penalties and changes in the order the narrator is
    given them (and so narrates them): goals first, then cards, stably sorted by
    minute, and each missed penalty and change slotted in after whatever had
    happened by then, added time included. A change filed at exactly 45 is the
    half-time one — ESPN stamps it so — and goes after the first half's added
    time."""
    events: list[tuple[str, Goal | Card | MissedPenalty | Change]] = \
        [("goal", g) for g in match.goals]
    events += [("card", c) for c in sorted(match.cards, key=lambda c: minute_key(c.minute))]
    events += [("woodwork", w) for w in match.woodwork]
    # By the whole minute, added time included: by its base alone a goal at 45+2
    # was told, and shown, before a booking at 45.
    events.sort(key=lambda e: minute_key(e[1].minute))

    later = [(minute_key(p.minute), "miss", p) for p in match.missed_pens]
    later += [((45, 99) if str(c.minute) == "45" else minute_key(c.minute), "sub", c)
              for c in changes(match)]
    for when, kind, ev in sorted(later, key=lambda x: x[0]):
        at = next((i + 1 for i in range(len(events) - 1, -1, -1)
                   if events[i][0] in ("miss", "sub") or minute_key(events[i][1].minute) <= when),
                  0)
        events.insert(at, (kind, ev))
    return _in_play_order(events)


def _in_play_order(events: list) -> list:
    """The events of one minute in the provider's order of play, when it gives
    every one of them a place. Goals-first told Real Ávila 1-3 Real Madrid's own
    goal at 90+1 before the penalty that hit the bar and came back off the
    keeper into the net. A minute holding a change, or anything without a
    place, keeps the order above."""
    out: list = []
    run: list = []
    for item in [*events, None]:
        if run and (item is None or minute_key(item[1].minute) != minute_key(run[0][1].minute)):
            if len(run) > 1 and all(getattr(ev, "seq", -1) >= 0 for _, ev in run):
                run.sort(key=lambda e: e[1].seq)
            out += run
            run = []
        if item is not None:
            run.append(item)
    return out


def _names(ev) -> list[str]:
    return ev.names if isinstance(ev, Change) else [ev.player]


def _align(events, toks: list[str]) -> list[int | None]:
    """Word index anchoring each event, or None. Picks strictly increasing
    positions maximising the summed mention scores (a tiny DP: a few events and
    a few mentions each)."""
    cands = []
    for kind, ev in events:
        keys = [k for name in _names(ev) for k in _name_keys(name)]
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
            if kind == "miss" and any(w in _MISS_WORDS or w in _PEN_WORDS for w in window):
                score += 1.0
            # "entra Louah por Nolla" is the change, whoever of the two scored.
            changing = any(w in _SUB_WORDS for w in toks[max(0, i - 4): i + 3])
            if kind == "sub":
                # The names of a change come in a cluster, and the card belongs
                # at its START: the mention with the most of the others still
                # to come wins, not whichever happens to sit by "entra".
                ahead = toks[i: i + 8 + 5 * len(ev.names)]
                told = sum(any(_hit(w, k) for w in ahead if w for k in _name_keys(name))
                           for name in ev.names)
                # One of its names alone, with no word for a change by it, is
                # that player doing something else ("marca el recién salido").
                if told < 2 and not changing:
                    continue
                score += 1.5 * told / len(ev.names) - 0.5 + (0.3 if changing else 0.0)
            elif changing:
                score -= 0.6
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


def _says_minute(word: str, minute: str) -> bool:
    """Whether a spoken word is this minute: "83", "83," or "90+1", but not the
    "2-1" of a score nor the "21" of another minute."""
    said = word.strip("¡!¿?.,;:()'\"«»")
    if not said[:1].isdigit() or "-" in said:
        return False
    return said.replace("'", "") in (str(minute).replace("'", ""), str(minute_num(minute)))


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


def _settle(kinds: list[str], wanted: list[float], total: float,
            final: float = _MIN["final"]) -> list[float]:
    """Turn wanted start times into real ones: the first scene starts at 0, each
    lasts at least its minimum, the last one still fits before `total`.

    The minimums push FORWARD (no scene is cut short by the next), but pulling
    back to fit the end only guarantees 1.2 s each: when the close runs out of
    room it is the final card and the call to action that get shorter, never a
    goal that is moved to before the voice has reached it."""
    mins = [final if k == "final" else _MIN[k] for k in kinds]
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


def _quiet(event) -> bool:
    """A change or a booking: what a reel can show in passing, or not at all,
    when the voice does not tell it. A goal, a penalty or a sending-off cannot."""
    kind, ev = event
    return kind == "sub" or (kind == "card" and ev.color != "Red")


def _place_unsaid_changes(events, wanted: list[float | None], impacts: list[float | None],
                          t_first: float, t_final: float) -> None:
    """Give a change or a booking the voice never mentions a short card right
    before whatever comes next, when the event before it has had its time;
    otherwise leave it out (its slot stays None). Spreading it evenly, as a goal
    is, would cut a goal's scene while the voice is still telling it. The
    bookings go unsaid when a reel that ran long stops reading them out, and
    then they were spread over the goals.

    The event before has had its time only once its moment is past, not merely
    _AFTER_EVENT after it opened: a goal whose shout closes a long sentence
    would otherwise end before "¡GOOOL!", and the scene, finding its shout
    outside it, puts the ball in the net a second after it opens — 33 goals in
    27 of the published reels, Leão's 87th-minute goal for Portugal against
    Uzbekistan five seconds early, under a 90+2' change."""
    i = 0
    while i < len(events):
        if wanted[i] is not None or not _quiet(events[i]):
            i += 1
            continue
        j = i
        while j < len(events) and wanted[j] is None and _quiet(events[j]):
            j += 1
        before = next((k for k in range(i - 1, -1, -1) if wanted[k] is not None), None)
        free = t_first + _AFTER_EVENT
        if before is not None:
            free = wanted[before] + _AFTER_EVENT
            if impacts[before] is not None:
                free = max(free, impacts[before] + _AFTER_IMPACT)
        nxt = next((wanted[k] for k in range(j, len(events)) if wanted[k] is not None), t_final)
        n = j - i
        if nxt - n * _UNSAID_SUB >= free:
            for k in range(i, j):
                wanted[k] = nxt - (j - k) * _UNSAID_SUB
        i = j


def _within(scene: Scene, hit: float | None, lead: float, tail: float, unknown: float) -> float:
    """The moment a scene turns on, inside the scene: `lead` after it opens and
    `tail` before it ends at the least. A moment the voice gives that falls
    just outside is brought to the nearest edge — put early instead, as when
    nothing is known, a penalty showed "¡AL LARGUERO!" while the voice was still
    telling the foul that won it. `unknown` is where it goes when the voice
    gives none."""
    dur = scene.end - scene.start
    lead = min(lead, dur * 0.4)
    if hit is None:
        return scene.start + max(lead, min(unknown, 0.45 * dur))
    return max(scene.start + lead, min(hit, scene.end - min(tail, dur * 0.3)))


def _lineup_start(until: float) -> float | None:
    """When elevens that are shown but not read out come up: straight after the
    hook, and early enough for both to be read before `until`, where the match
    itself begins. None when there is no such room."""
    if until - _MIN["hook"] < 2 * _MIN["lineup"]:
        return None
    return max(_MIN["hook"], min(_MIN["hook"] + 0.4, until - 2 * _LINEUP_GOOD))


def _follow(toks: list[str], pieces) -> list[tuple[int, object]] | None:
    """Where a sentence of known pieces is spoken: (word index, player) for each
    piece, or None when it is not in the narration. The voice engine may split
    or join a word ("Alexander-Arnold"), so a word that does not match is
    skipped as long as the sentence as a whole is there."""
    want = [(tok, k) for k, (text, _) in enumerate(pieces) for w in text.split() if (tok := _tok(w))]
    head = [tok for tok, _ in want[:4]]
    start = next((i for i in range(len(toks)) if toks[i: i + len(head)] == head), None)
    if start is None:
        return None
    at: dict[int, int] = {}
    j = start
    matched = 0
    for tok, k in want:
        found = next((i for i in range(j, min(j + 4, len(toks))) if _hit(toks[i], tok)), None)
        if found is None:
            continue
        matched += 1
        at.setdefault(k, found)
        j = found + 1
    if matched < 0.8 * len(want):
        return None
    out, last = [], start
    for k, (_, player) in enumerate(pieces):
        last = at.get(k, last)
        out.append((last, player))
    return [*out, (j, None)]                    # closed by the word after it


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

    # The elevens, when they are read out: found first and then blanked, because
    # they name every scorer and every man booked before anything has happened.
    from .lineup_speech import spoken_elevens
    elevens = spoken_elevens(match)
    heard = [_follow(toks, pieces) for _, pieces in elevens]
    read_out = bool(heard) and all(h is not None for h in heard)
    t_first = _MIN["hook"]
    if read_out:
        for h in heard:
            for i in range(h[0][0], h[-1][0]):
                toks[i] = ""
        end = heard[-1][-1][0]
        t_first = times[end] - _PRE_ROLL if end < len(times) else times[-1]
    # The man of the match, when he is read out: blanked too, because it names
    # a scorer once more, after the last goal (see mvp.py).
    from .mvp import mvp_sentence
    said = mvp_sentence(match)
    heard_mvp = _follow(toks, [(said, None)]) if said else None
    mvp_i = None
    if heard_mvp is not None:
        mvp_i = heard_mvp[0][0]
        for i in range(mvp_i, heard_mvp[-1][0]):
            toks[i] = ""
    picks = _align(events, toks)
    scores = running_scores(match, events)

    # Where the narration closes: the final-score line, then the call to action.
    # Searched only after the last anchored event (or, with none, past the first
    # third, where an intro saying "final" would otherwise be taken for it).
    anchored = [p for p in picks if p is not None]
    after = anchored[-1] + 1 if anchored else len(toks) // 3
    final_i = _first(toks, _FINAL_WORDS, after)
    # A shoot-out is told after the last event and before the closing: FC
    # Cartagena 1-1 Sevilla kept its last booking on screen through every kick.
    # With the kicks on record they get a scene of their own as the voice
    # reaches them; without, the final card — "PENALTIS 0-2" on it — comes up.
    t_kicks = None
    if match.went_to_penalties or match.status == "PEN":
        kicks = _first(toks, _SHOOTOUT_WORDS, after)
        if kicks is not None and (final_i is None or kicks < final_i):
            if match.shootout:
                t_kicks = times[kicks] - _PRE_ROLL
            else:
                final_i = kicks
    if final_i is None:
        final_i = _first(toks, {"posesion"}, after)
    # The MVP is told on the final card, with the statistics: it comes up by
    # then at the latest.
    if mvp_i is not None and (final_i is None or final_i > mvp_i):
        final_i = mvp_i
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
    shouted: set[int] = set()           # the shouts already given to a goal
    waiting: int | None = None          # the goal before, when it has no shout yet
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
        # Only within the event's own sentence: the sentence before may name
        # the same player for something else — the victim of a foul, say.
        own = _sentence_start(words, pos)
        floor = max(prev + 1, pos - 14, own)
        early = [j for j in range(floor, pos)
                 if _says_minute(words[j]["text"], ev.minute)
                 or any(_hit(toks[j], k) for k in assist_keys)]
        if early:
            t = min(t, times[early[0]] - _PRE_ROLL)
        # A sentence that is this event's from its first word opens its scene:
        # "Cambio en el Real Ávila en el 78: entra Aniekan por González" left the
        # change before it on screen until the minute was said.
        if prev < own:
            t = min(t, times[own] - _PRE_ROLL)
            # ... and so does the sentence before it, when that one says this
            # event's minute and is nobody else's: "En el 90+1, Militão derriba
            # a Fustos: penalti. Lo lanza el propio Fustos y ¡al larguero!".
            told = next((j for j in range(max(prev + 1, own - 40), own)
                         if _says_minute(words[j]["text"], ev.minute)), None)
            if told is not None:
                t = min(t, times[max(prev + 1, _sentence_start(words, told))] - _PRE_ROLL)
        impact = None
        if kind == "goal":
            # A shout right before the name ("¡GOOOL de Laporte!") is this goal's
            # — unless it is the one that closed the goal before: "…al fondo,
            # ¡GOOOL! Al minuto 28 Robert Navarro dispara…" put Navarro's ball in
            # the net on Gerenabarrena's shout, and cut Gerenabarrena's scene a
            # second short of it. So it has to be one no goal has taken; and
            # when the goal before is still without its shout, one that closed
            # the sentence before this one is that goal's.
            own = max(prev + 1, _sentence_start(words, pos))
            back = [j for j in range(max(0, pos - 5), pos)
                    if _SHOUT.match(toks[j]) and j > prev and j not in shouted]
            if back and back[-1] < own and waiting is not None:
                impacts[waiting] = times[back[-1]]
                shouted.add(back.pop())
            if back:
                impact = times[back[-1]]
                shouted.add(back[-1])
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
                    shouted.add(ahead[0])
            waiting = e if impact is None else None
        if kind == "miss":
            # The ball is stopped, or flies off, on the word that says so.
            nxt = next((p for p in picks[e + 1:] if p is not None), len(toks))
            said = [j for j in range(max(prev + 1, pos - 6), min(nxt, pos + 30))
                    if toks[j] in _MISS_WORDS]
            if said:
                impact = times[said[0]]
        if kind == "woodwork":
            # The ball hits the bar on the word that says so.
            nxt = next((p for p in picks[e + 1:] if p is not None), len(toks))
            said = [j for j in range(max(prev + 1, pos - 6), min(nxt, pos + 30))
                    if toks[j] in _WOOD_WORDS]
            if said:
                impact = times[said[0]]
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

    # Unnamed goals and cards are spread evenly between the neighbours that were
    # found; unnamed changes only go where they take nothing from them.
    lo, hi = t_first, t_final
    known = [(i, t) for i, t in enumerate(wanted) if t is not None]
    for i, t in enumerate(wanted):
        if t is not None or _quiet(events[i]):
            continue
        prev = max(((j, v) for j, v in known if j < i), default=(-1, lo))
        nxt = min(((j, v) for j, v in known if j > i), default=(len(wanted), hi))
        frac = (i - prev[0]) / (nxt[0] - prev[0])
        wanted[i] = prev[1] + (nxt[1] - prev[1]) * frac

    _place_unsaid_changes(events, wanted, impacts, t_first, t_final)
    shown = [e for e in range(len(events)) if wanted[e] is not None]

    # The elevens go between the hook and the first thing that happens.
    first = wanted[shown[0]] if shown else t_final
    if read_out:
        xi_at = [times[h[0][0]] - _PRE_ROLL for h in heard]
    else:
        t_xi = _lineup_start(first) if elevens else None
        if t_xi is None:
            elevens = []
        xi_at = [t_xi + (first - t_xi) * k / len(elevens) for k in range(len(elevens))]

    kicks_shown = [t_kicks] if t_kicks is not None else []
    kinds = (["hook"] + ["lineup"] * len(elevens) + [events[e][0] for e in shown]
             + ["shootout"] * len(kicks_shown) + ["final", "outro"])
    # Time to read the statistics, out of what the closing has beyond its own.
    hold = _MIN["final"]
    stats = match.stats or {}
    if stats.get(match.home) and stats.get(match.away):
        hold = max(hold, min(_FINAL_WITH_STATS, total - _MIN["outro"] - t_final))
    starts = _settle(kinds, [0.0, *xi_at, *(wanted[e] for e in shown), *kicks_shown, t_final,
                             t_cta], total, hold)
    # What a scene turns on — the ball in the net, the save, the red card — is
    # seen before the next scene sweeps in. The shout closes its sentence and the
    # next one opens a breath later, so a goal was on screen for half a second
    # after it went in. The next scene waits, as long as it keeps its own time.
    first_event = 1 + len(elevens)
    for k, e in enumerate(shown):
        i = first_event + k
        hit = impacts[e]
        if hit is None or hit < starts[i] or i + 1 >= len(starts):
            continue
        room = (starts[i + 2] if i + 2 < len(starts) else total) - 1.2
        after = impacts[shown[k + 1]] if k + 1 < len(shown) else None
        if after is not None:
            room = min(room, after - 0.7)
        if kinds[i + 1] == "final" and mvp_i is not None:
            room = min(room, times[mvp_i] - _PRE_ROLL)      # up when he is named
        starts[i + 1] = max(starts[i + 1], min(hit + _AFTER_IMPACT, room))
    ends = starts[1:] + [total]

    scenes = []
    for i, kind in enumerate(kinds):
        scene = Scene(kind=kind, start=starts[i], end=ends[i])
        if kind == "lineup":
            scene.lineup = elevens[i - 1][0]
            if read_out:
                at = {id(p): times[w] for w, p in heard[i - 1] if p is not None}
                scene.named = [at.get(id(p)) for p in scene.lineup.players]
        elif 0 < i <= len(elevens) + len(shown):
            e = shown[i - 1 - len(elevens)]
            scene.event = events[e][1]
            if scores is not None:
                scene.score_before, scene.score_after = scores[e]
            if kind == "goal":
                scene.impact = _within(scene, impacts[e], 0.7, 0.25, 1.4)
                if passes[e] is not None and scene.start <= passes[e] < scene.impact:
                    scene.pass_at = passes[e]
            elif kind in ("miss", "woodwork"):
                scene.impact = _within(scene, impacts[e], 0.8, 0.5, 1.5)
            elif kind == "card" and scene.event.color == "Red":
                # The red lands on "roja"/"expulsado", like a goal on its shout.
                scene.impact = _within(scene, impacts[e], 0.4, 0.3, 0.5)
        elif kind == "final" and mvp_i is not None:
            scene.mvp_at = times[mvp_i] - _PRE_ROLL
        scenes.append(scene)
    return scenes
