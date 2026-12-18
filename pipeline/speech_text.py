"""
speech_text.py — where one spoken sentence ends and the next begins.

The opening, the elevens, the substitutions, the MVP and the goodbye are written
from the data and slipped into the narrator's script between its sentences, so
all of them have to agree on what a sentence is. Two things the plain rule ("a
full stop, then a space") got wrong, both heard in published reels:

    "…al fondo de la red, ¡GOOOL! y el marcador queda 0-2."
        The shout ends in "!" and the sentence goes on. A change slotted in
        there was read between the goal and its score: "¡GOOOL! Al 64, cambio en
        el Real Madrid: entra Bernardo Silva por Thiago Pitarch. y el marcador
        queda 0-2."
    "…y el marcador pasa a 0-1. Al minuto 30…"
        The "1." of a score was taken for an initial, like the "G." of "G.
        Nolla", so the two sentences were one and the changes of the minutes
        between them had nowhere to go.

So a sentence ends at . ! ? … followed by a space, unless that full stop belongs
to a one-letter initial, or what follows starts in lower case.
"""

import re
import zlib

# A place a sentence may end: . ! ? … and the gap after it, when what follows
# does not start in lower case.
_GAP = re.compile(r"(?<=[.!?…])(\s+)(?=[^\sa-záéíóúüñàèòç])")
# The word a gap follows, when it is one capital letter and a full stop.
_ONE_LETTER = re.compile(r"(?:^|(?<=\s))[^\W\d_]\.$")
_WORDS_BEFORE = re.compile(r"(?:(\S+)\s+)?(\S+)\s+([^\W\d_])\.$")


def _is_initial(before: str) -> bool:
    """Whether the text up to a gap ends in a player's initial ("marca G." of
    "G. Nolla") and not in a sentence. One letter and a full stop is an initial
    — unless it is the B or C a reserve side is written with, after its name:
    "…y la Real Sociedad B." ended no sentence, and the elevens that go after
    the opening line went to the end of the reel. The name is a capitalised
    word in the middle of a sentence; "Marca B. Díaz" opens one."""
    if not _ONE_LETTER.search(before):
        return False
    m = _WORDS_BEFORE.search(before)
    if not m or m.group(3) not in "BC":
        return True
    first, word = m.group(1), m.group(2)
    mid_sentence = first is not None and first[-1] not in ".!?…"
    return not (mid_sentence and word[:1].isupper() and word[-1].isalnum())


def _gaps(text: str) -> list[re.Match]:
    return [m for m in _GAP.finditer(text) if not _is_initial(text[:m.start()])]


def split(text: str) -> tuple[list[str], list[str]]:
    """(sentences, the gap after each one). "".join of them, interleaved, is the
    text again."""
    sentences, gaps, at = [], [], 0
    for m in _gaps(text):
        sentences.append(text[at:m.start()])
        gaps.append(m.group(1))
        at = m.end()
    return [*sentences, text[at:]], [*gaps, ""]


def first_end(text: str) -> int:
    """Where the first sentence's gap ends, or len(text) for a single sentence."""
    found = _gaps(text)
    return found[0].end() if found else len(text)


def seed_of(fixture_id) -> int:
    """A number that is the same for a match every time it is rendered, and
    different from one match to the next: what the wordings written from the data
    rotate on, so two reels do not open, change and close on the same words."""
    return zlib.crc32(str(fixture_id).encode())
