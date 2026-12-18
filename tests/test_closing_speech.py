"""The goodbye, written from the data.

Asked for a call to action in its own words, the model copied the example it
was shown: every reel of a week closed on "¡Déjanos tu opinión en los
comentarios! Y si te ha gustado, suscríbete y dale like para más resúmenes."
"""

import pytest

from pipeline import speech_text
from pipeline.closing_speech import (
    _ASK,
    _INVITE,
    comment_question,
    goodbye,
    result_shape,
    with_closing,
    without_goodbye,
)
from pipeline.match_monitor import Goal, Match
from pipeline.mvp import with_mvp
from pipeline.scene_timeline import _CTA_WORDS, _tok, build


def _match(h, a, fixture_id=1, **kw):
    return Match(fixture_id, kw.pop("status", "FT"), "Ajax Amsterdam", "Getafe", h, a, **kw)


COMEBACK = dict(goals=[Goal("Aaron Bouwman", "Ajax Amsterdam", "21", "Normal Goal"),
                       Goal("Alberto Risco", "Getafe", "83", "Normal Goal"),
                       Goal("Zaid Romero", "Getafe", "87", "Normal Goal")])


@pytest.mark.parametrize("match, shape", [
    (_match(1, 2, **COMEBACK), "comeback"), (_match(2, 2), "draw"), (_match(0, 0), "goalless"),
    (_match(0, 6), "rout"), (_match(3, 1), "clear"), (_match(1, 0), "tight"),
    (_match(1, 1, status="PEN", home_pens=0, away_pens=2), "penalties"),
    (_match(None, None), "unknown"),
])
def test_the_question_fits_what_happened(match, shape):
    assert result_shape(match) == shape
    for fixture_id in range(40):
        match.fixture_id = fixture_id
        asked = comment_question(match)
        assert asked.startswith("¿") and asked.endswith("?")
        assert asked in [q.format(winner="el Getafe") for q in _ASK[shape]]


def test_a_match_keeps_its_goodbye_and_two_matches_do_not_share_one():
    assert goodbye(_match(3, 1, "laliga-401882772")) == goodbye(_match(3, 1, "laliga-401882772"))
    said = {goodbye(_match(3, 1, f"laliga-{n}")) for n in range(401882760, 401882800)}
    assert len(said) >= 8


def test_every_sentence_of_it_brings_the_closing_card_up():
    """The reel's last scene starts on the question and stays for the
    invitation, which it knows by these words; and it says "suscríbete", the
    word on YouTube's button."""
    for invite in _INVITE:
        assert "suscríbete" in invite.lower() and "síguenos" not in invite.lower()
        for sentence in speech_text.split(invite)[0]:
            assert {_tok(w) for w in sentence.split()} & _CTA_WORDS, sentence


def test_a_narrator_that_said_goodbye_anyway_is_not_heard_twice():
    script = ("Al 5 marca X, ¡GOOOL! Y termina 1-3. ¿Qué les pareció la victoria? ¡Déjanos tu "
              "opinión en los comentarios! Y si te ha gustado, suscríbete y dale like.")
    assert without_goodbye(script) == "Al 5 marca X, ¡GOOOL! Y termina 1-3."
    closed = with_closing(script, _match(1, 3))
    assert closed.startswith("Al 5 marca X, ¡GOOOL! Y termina 1-3.\n\n¿")
    assert closed.count("?") == 1 and "Déjanos tu opinión" not in closed
    # A script that is only a question keeps it: there is nothing else to say.
    assert without_goodbye("¿Qué les pareció?") == "¿Qué les pareció?"


def test_the_mvp_is_named_before_the_goodbye():
    m = _match(1, 2, goals=[*COMEBACK["goals"][:2],
                            Goal("Alberto Risco", "Getafe", "87", "Normal Goal")])
    said = with_mvp(with_closing("En el 87 marca Alberto Risco, ¡GOOOL! Y termina 1-2.", m), m)
    assert said.index("Y termina 1-2.") < said.index("Y nuestro MVP es Alberto Risco.") \
        < said.index(comment_question(m))


def test_the_closing_card_comes_up_on_the_question():
    m = _match(0, 1, goals=[Goal("Zaid Romero", "Getafe", "87", "Normal Goal")])
    sentences, _ = speech_text.split(with_mvp(
        with_closing("Resumen del partido. En el 87 marca Zaid Romero, ¡GOOOL! Final del "
                     "partido: Ajax Amsterdam 0-1 Getafe.", m), m))
    cues, t = [], 0.0
    for s in sentences:
        cues.append({"start": t, "end": t + len(s) / 17.0, "text": s})
        t = cues[-1]["end"] + 0.08
    scenes = build(m, cues, t)
    outro = scenes[-1]
    asked = next(c for c in cues if c["text"].startswith("¿"))
    assert outro.kind == "outro" and abs(outro.start - (asked["start"] - 0.25)) < 0.3
