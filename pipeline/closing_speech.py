"""
closing_speech.py — the goodbye a reel ends on.

"¿Remontada merecida? Te leemos en los comentarios. Suscríbete y dale like para
más resúmenes." Written here, not by the LLM. Asked for a call to action "in its
own words", the model copied the example it was shown, and every reel of the
week closed on the same sentence: "¡Déjanos tu opinión en los comentarios! Y si
te ha gustado, suscríbete y dale like para más resúmenes." The judge, for its
part, kept marking that sentence as off-tone in a match summary.

So the narrator stops at the final score, and the goodbye is put together here
from what the result was: a question that fits it — never a comeback, a win or a
draw that did not happen — and an invitation to comment, like and subscribe,
both taken in turn from a few wordings so two reels in a row do not end alike.
The question is the one the closing card shows.
"""

from . import speech_text
from .match_monitor import Match
from .opening_speech import _the

# Questions by the shape of the result. Each is one a viewer can answer in a
# word, which is what makes a comment likely.
_ASK = {
    "unknown": ("¿Qué te pareció el partido?",),
    "penalties": ("¿Quién merecía pasar?", "¿Mereció pasar {winner}?",
                  "¿Quién fue mejor antes de los penaltis?"),
    "draw": ("¿Fue justo el empate?", "¿Quién mereció más en este empate?",
             "¿Empate justo, o alguien mereció ganar?"),
    "goalless": ("¿Quién mereció más en este empate?", "¿Fue justo el empate?"),
    "comeback": ("¿Qué te pareció la remontada?", "¿Remontada merecida?",
                 "¿Te esperabas esta remontada?"),
    "rout": ("¿Qué te pareció la goleada?", "¿Cuál fue el mejor gol de la goleada?",
             "¿Te esperabas una goleada así?"),
    "clear": ("¿Qué te pareció la victoria?", "¿Victoria merecida?",
              "¿Cuál fue el mejor gol del partido?"),
    "tight": ("¿Qué te pareció el partido?", "¿Victoria justa?",
              "¿Quién fue el mejor del partido?"),
}

# The invitation. Every sentence of every one names the comments, the like or
# the subscription: the reel's last card comes up on those words.
_INVITE = (
    "Déjanos tu respuesta en los comentarios. Suscríbete y dale like para más resúmenes.",
    "Te leemos en los comentarios. Y si te ha gustado, suscríbete para no perderte el "
    "próximo resumen.",
    "Cuéntanoslo en los comentarios, deja tu like y suscríbete al canal.",
    "Responde en los comentarios. Y suscríbete, que aquí tienes el resumen de cada partido.",
)


def result_shape(match: Match) -> str:
    """Which kind of result this was, for the question that fits it."""
    from .narrator import _was_comeback
    h, a = match.home_goals, match.away_goals
    if h is None or a is None:
        return "unknown"
    if match.went_to_penalties or match.status == "PEN":
        return "penalties"
    if h == a:
        return "draw" if h else "goalless"
    if _was_comeback(match):
        return "comeback"
    diff = abs(h - a)
    return "rout" if diff >= 4 else "clear" if diff >= 2 else "tight"


def comment_question(match: Match) -> str:
    """The question this match closes on: the same one every time it is
    rendered, a different wording from the last match of its kind."""
    shape = result_shape(match)
    options = _ASK[shape]
    winner = match.winner
    if not winner:                       # nobody to name: only the questions that name none
        options = tuple(q for q in options if "{winner}" not in q)
    asked = options[speech_text.seed_of(match.fixture_id) % len(options)]
    return asked.format(winner=_the(winner)) if winner else asked


def goodbye(match: Match) -> str:
    """The question and the invitation, as they are said."""
    seed = speech_text.seed_of(match.fixture_id)
    return f"{comment_question(match)} {_INVITE[(seed // 3) % len(_INVITE)]}"


def _is_goodbye(sentence: str) -> bool:
    from .scene_timeline import _CTA_WORDS, _tok
    return "?" in sentence or bool({_tok(w) for w in sentence.split()} & _CTA_WORDS)


def without_goodbye(script: str) -> str:
    """The script up to its last word on the match: a narrator that said goodbye
    anyway, out of habit, is not heard saying it twice."""
    sentences, gaps = speech_text.split(script.strip())
    end = len(sentences)
    while end > 1 and _is_goodbye(sentences[end - 1]):
        end -= 1
    return "".join(s + g for s, g in zip(sentences[:end], gaps[:end], strict=True)).rstrip()


def with_closing(script: str, match: Match) -> str:
    """The script with the goodbye written from the data in place of any the
    narrator added."""
    return f"{without_goodbye(script)}\n\n{goodbye(match)}"
