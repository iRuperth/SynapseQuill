"""A penalty that is not scored has to be told.

They reached the narrator only as a line of commentary, through a filter that
looked for "misses the penalty" where ESPN writes "Penalty missed": of the 13
penalties sent off target in the match cache, 10 were never mentioned — among
them Harry Kane's, Lionel Messi's and Javi Puado's in the 97th minute of
Espanyol 1-1 Celta. They are events now, with a scene of their own.
"""

import pytest

from agents.guardrail import facts_check
from pipeline import goal_play
from pipeline.data_sources.espn import _key_notes, _missed_penalties
from pipeline.match_monitor import Goal, Match, MissedPenalty
from pipeline.narrator import _extra_rules, _facts_block


def _event(text, player="X", team="Espanyol", minute="90'+7'", kind="Penalty - Missed", **kw):
    return {"type": {"text": kind}, "text": text, "clock": {"displayValue": minute},
            "team": {"displayName": team},
            "participants": [{"athlete": {"displayName": player}}], **kw}


PUADO = "Penalty missed. Javi Puado (Espanyol) right footed shot is too high."
PINO = ("Penalty saved. Yéremy Pino (Crystal Palace) right footed shot saved in the bottom "
        "left corner by Unai Marrero (Real Sociedad).")
YAMAL = ("Penalty missed! Still Barcelona 0, Villarreal 2. Lamine Yamal (Barcelona) hits the "
         "right post with a left footed shot.")


@pytest.mark.parametrize("text, outcome, keeper", [
    (PUADO, "wide", ""),
    (PINO, "saved", "Unai Marrero"),
    (YAMAL, "woodwork", ""),
    ("Penalty missed. Harry Kane (England) right footed shot is close, but misses to the "
     "right.", "wide", ""),
    ("Penalty saved. Gastón Valles (Sabadell) right footed shot saved in the centre of the "
     "goal.", "saved", ""),
])
def test_every_wording_espn_uses_is_read(text, outcome, keeper):
    (got,) = _missed_penalties({"keyEvents": [_event(text)]})
    assert (got.outcome, got.keeper, got.minute) == (outcome, keeper, "90+7")


def test_the_sentence_decides_when_the_event_type_disagrees():
    """"Penalty - Missed" on an event whose text reads "Penalty saved. Riki de
    Moraes ... by Jon Arrasate"."""
    text = ("Penalty saved. Riki de Moraes (Mirandes) right footed shot saved in the centre "
            "of the goal by Jon Arrasate (Atlético Tordesillas).")
    (got,) = _missed_penalties({"keyEvents": [_event(text, "Riki de Moraes", "Mirandes")]})
    assert (got.player, got.outcome, got.keeper) == ("Riki de Moraes", "saved", "Jon Arrasate")


def test_a_line_that_names_the_goalkeeper_is_not_taken_for_the_taker():
    """The terse feed of the early cup rounds names who SAVED it."""
    text = "Jon Arrasate Barbarin (Atlético Tordesillas) Penalty - Saved at 86'"
    assert _missed_penalties({"keyEvents": [
        _event(text, "Jon Arrasate Barbarin", kind="Penalty - Saved")]}) == []


def test_a_shootout_kick_is_not_a_penalty_of_the_match():
    assert _missed_penalties({"keyEvents": [_event(PUADO, shootout=True)]}) == []


def _said(text, minute):
    return {"text": text, "time": {"displayValue": minute}}


def test_the_notes_keep_how_it_was_won_and_not_the_miss_twice():
    won = "Penalty Espanyol. Roberto Fernández draws a foul in the penalty area."
    notes = _key_notes({"keyEvents": [_event(PUADO)],
                        "commentary": [_said(won, "90'+1'"), _said(PUADO, "90'+7'")]})
    assert notes == [f"90+1 · {won}"]


def test_the_misses_of_a_shootout_are_still_told():
    """ESPN has them in the commentary alone. CE Europa 4-4 Rayo Vallecano was
    decided by three of them, and they must survive however many notes the two
    hours before them left."""
    var = "VAR Decision: No Goal."
    kicks = [PINO, "Penalty missed. Andrei Ratiu (Rayo Vallecano) right footed shot is too high."]
    notes = _key_notes({"keyEvents": [], "commentary": [
        *[_said(var, f"{m}'") for m in range(10, 90, 10)], *[_said(k, "120'") for k in kicks]]})
    assert notes[:6] == [f"{m} · {var}" for m in range(10, 70, 10)]
    assert notes[6:] == [f"Penalty shoot-out · {k}" for k in kicks]


@pytest.mark.parametrize("text, where, inside", [
    (PUADO, "Por encima del larguero", False),
    (PINO, "Abajo a la izquierda", True),
    (YAMAL, "Al palo derecho", False),
    ("Penalty missed! Still Rayo Vallecano 0, Elche 2. Pathé Ciss (Rayo Vallecano) hits the "
     "bar with a right footed shot.", "Al larguero", False),
    ("Penalty missed. Estéban Lepaul (Rennes) right footed shot is close, but misses to the "
     "left.", "Fuera, por la izquierda", False),
    ("Penalty saved. Amine Gouiri (Marseille) right footed shot saved in the top centre of "
     "the goal by Svetoslav Vutsov (Levski Sofia).", "Arriba, al centro", True),
])
def test_the_ball_is_drawn_where_the_sentence_puts_it(text, where, inside):
    play = goal_play.parse_miss(text)
    u, v = play.target
    assert play.where == where
    assert (abs(u) < 1 and v < 1) == inside


def test_an_unknown_wording_draws_no_ball():
    assert goal_play.parse_miss("Penalty missed.").target is None


def _match():
    return Match(1, "FT", "Espanyol", "Celta Vigo", 1, 0, venue="RCDE Stadium",
                 goals=[Goal("Javi Hernandez", "Espanyol", "16", "Normal Goal")],
                 missed_pens=[MissedPenalty("Javier Puado", "Espanyol", "90+7", "wide",
                                            description=PUADO)])


def test_the_narrator_is_handed_the_miss_as_an_event_and_told_to_tell_it():
    facts = _facts_block(_match())
    assert "minute 90+7: PENALTY NOT SCORED — taken by Javier Puado of Espanyol, off target" \
        in facts
    assert "you MUST tell every one" in _extra_rules(_match(), "full")
    assert _extra_rules(Match(1, "FT", "A", "B", 0, 0), "full") == ""


def test_telling_the_miss_is_not_an_invented_penalty():
    text = ("Javi Hernandez adelanta al Espanyol, ¡GOOOL! Y en el añadido, penalti: Javier "
            "Puado dispara y la manda fuera. Termina 1-0 para el Espanyol ante el Celta de "
            "Vigo.")
    assert facts_check(_match(), text) == {"ok": True, "issues": []}


def test_a_penalty_in_a_match_without_one_is_still_caught():
    m = _match()
    m.missed_pens = []
    issues = facts_check(m, "Javi Hernandez marca y luego falla un penalti. Termina 1-0.")["issues"]
    assert any("penalty" in i for i in issues)
