"""
card_speech.py — the bookings, said out loud.

"Amarilla en el 30 para Óscar De Frutos, por una falta." Written here and not by
the LLM, like the elevens and the changes. A booking is four facts — who, when,
which colour, why — and the model added nothing to them but ways of getting them
wrong: a red told as a yellow, a reason nobody gave, "el VAR revisa" for a card
shown with no review, and the same sentence nine times over ("Al minuto 35 X se
lleva la tarjeta amarilla por una falta. Al minuto 44 Y recibe la tarjeta
amarilla por una falta."). Most of the narrator's prompt was rules about cards.

From the data they are told the way a commentator gets them out of the way:

    one booking      "En el 57, Boubacar Bonfing Diallo ve la amarilla por una falta."
    a run of them    "Amarillas para Mario Martín en el 25 y para Abdel Abqar en
                      el 28, las dos por falta."
    a sending-off    "Al 5, ¡roja directa para Tolu Arokodare por conducta
                      violenta! El Ajax se queda con diez."

A run is bookings with nothing else between them — no goal, no change — so
telling them together moves nothing out of its place. Sendings-off are never
folded into one: each is a moment of its own, with how many its side is left
with, counted here rather than by anybody's arithmetic.
"""

import re

from .change_speech import _the_team
from .match_monitor import Card, Match
from .scoreline import side_of

# Why a card was shown, ESPN's words -> the commentator's. These six are the
# whole vocabulary of the 3,000 bookings in the match cache; a reason that is
# not here is not said, rather than translated on a guess.
_WHY = {
    "a bad foul": "por una falta",
    "handball": "por mano",
    "hand ball": "por mano",
    "excessive celebration": "por la celebración",
    "violent conduct": "por conducta violenta",
    "dissent": "por protestar",
    "time wasting": "por perder tiempo",
}
_ON = re.compile(r"^(a bad foul) on (.+)$", re.IGNORECASE)
_MEN = {10: "diez", 9: "nueve", 8: "ocho", 7: "siete"}
_COUNT = {2: "Dos", 3: "Tres"}
# How many bookings one sentence holds before it stops being one breath.
_RUN_MOST = 3


def _why(card: Card) -> str:
    """' por una falta sobre Raúl Dacosta', or '' when no reason is given."""
    reason = (card.reason or "").strip()
    if m := _ON.match(reason):
        return f" por una falta sobre {m.group(2).strip()}"
    said = _WHY.get(reason.lower())
    return f" {said}" if said else ""


def _upgraded(match: Match, card: Card) -> bool:
    """Whether the VAR turned this card into a red ("VAR Decision: Card upgraded
    Tolu Arokodare (Ajax)" among the notes)."""
    return any("card upgraded" in n.lower() and card.player in n for n in match.notes or [])


def _left(match: Match, card: Card) -> int | None:
    """How many men a sending-off leaves his side with, or None when he was not
    on the pitch to begin with (a red shown to the bench)."""
    side = side_of(match, card.team)
    xi = match.home_lineup if side == match.home else match.away_lineup
    if xi is not None:
        played = {p.name for p in xi.players} | {s.on for s in match.subs}
        if card.player not in played:
            return None
    from .scene_timeline import minute_key
    gone = [c for c in match.cards if c.color == "Red" and side_of(match, c.team) == side
            and (minute_key(c.minute), c.seq) <= (minute_key(card.minute), card.seq)]
    return 11 - max(1, len(gone))


def red_sentence(match: Match, card: Card, shape: int = 0) -> str:
    """A sending-off: the minute, the colour before the name so the card on
    screen turns on the word, and what it leaves his side with."""
    m, who, why = card.minute, card.player, _why(card)
    var = ", tras la revisión del VAR," if _upgraded(match, card) else ","
    # Sources that do not flag a second booking still list the first one.
    second = card.second_yellow or any(
        c.color == "Yellow" and c.player == card.player for c in match.cards)
    if second:
        told = (f"Al {m}{var} segunda amarilla para {who}{why}: ¡expulsado!",
                f"En el {m}{var} ¡expulsado {who}! Segunda amarilla{why}.")[shape % 2]
    else:
        told = (f"Al {m}{var} ¡roja directa para {who}{why}!",
                f"En el {m}{var} ¡expulsado {who}! Roja directa{why}.")[shape % 2]
    left = _left(match, card)
    side = side_of(match, card.team)
    if left is None or side is None or left not in _MEN:
        return told
    team = _the_team(side)
    return f"{told} {team[:1].upper()}{team[1:]} se queda con {_MEN[left]}."


def yellow_sentence(cards: list[Card], shape: int = 0) -> str:
    """One booking, or a run of up to three told in one breath."""
    if len(cards) == 1:
        c = cards[0]
        m, who, why = c.minute, c.player, _why(c)
        return (f"Al {m}, amarilla para {who}{why}.",
                f"En el {m}, {who} ve la amarilla{why}.",
                f"Amarilla en el {m} para {who}{why and ',' + why}.",
                f"Minuto {m}, amarilla para {who}{why}.")[shape % 4]
    whys = [_why(c) for c in cards]
    # One reason shared by all of them is said once, at the end.
    shared = whys[0] if len(set(whys)) == 1 and whys[0] == " por una falta" else None
    tail = ""
    if shared:
        whys = [""] * len(cards)
        tail = ", las dos por falta" if len(cards) == 2 else ", todas por falta"
    if len({c.minute for c in cards}) == 1:
        names = [c.player + w for c, w in zip(cards, whys, strict=True)]
        told = ", ".join(names[:-1]) + " y " + names[-1]
        return f"Amarillas en el {cards[0].minute} para {told}{tail}."
    parts = [f"{c.player} en el {c.minute}{w}" for c, w in zip(cards, whys, strict=True)]
    if len(cards) == 2 and shape % 2 == 0:
        return f"Amarillas para {parts[0]} y para {parts[1]}{tail}."
    told = ", ".join(parts[:-1]) + " y " + parts[-1]
    return f"{_COUNT[len(cards)]} amarillas seguidas: {told}{tail}."


def runs(cards: list[Card]) -> list[list[Card]]:
    """Consecutive bookings as the sentences that tell them: yellows together,
    at most three to a sentence and as evenly as they split; a red on its own."""
    out: list[list[Card]] = []
    run: list[Card] = []

    def close() -> None:
        n = len(run)
        groups = -(-n // _RUN_MOST) if n else 0
        at = 0
        for g in range(groups):
            take = n // groups + (1 if g < n % groups else 0)
            out.append(run[at:at + take])
            at += take
        run.clear()

    for c in cards:
        if c.color == "Red":
            close()
            out.append([c])
        else:
            run.append(c)
    close()
    return out
