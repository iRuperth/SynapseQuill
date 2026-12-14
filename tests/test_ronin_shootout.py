"""A cup tie settled on penalties must come through with its score.

roninfc.digital used to fold the shoot-out into BOTH score fields of its JSON,
split where it prints its dash: Rōnin's Copa de Catalunya exit on 4 November
arrived as homeScore "2 (3" and awayScore "5) 2" — 2-2, 3-5 on penalties. Read
as plain numbers they are neither, so the match came through finished with no
score at all, and the reel narrated a goalless draw that every check accepted.
The rebuilt site prints the shoot-out in a <small> under the score instead, and
the same four cases still hold.
"""

from pipeline.data_sources.ronin_digital import parse_match
from tests.test_ronin_digital import page


def _cup(score, shootout="", state="Finalizado"):
    return parse_match("cp-san-cristobal-2026-11-04", page(
        "Rōnin FC", "CP San Cristóbal", score=score, shootout=shootout, state=state,
        code="2027258799", competition="Copa Catalunya", jornada="", ronda="1/32",
        start="2026-11-04T20:30:00+01:00"))


def test_the_shootout_is_read_as_a_draw_plus_penalties():
    m = _cup("2-2", shootout="3-5")
    assert (m.home_goals, m.away_goals) == (2, 2)
    assert (m.home_pens, m.away_pens) == (3, 5)
    assert m.went_to_penalties and m.winner == "CP San Cristóbal"


def test_a_plain_result_is_unchanged():
    m = _cup("5-2")
    assert (m.home_goals, m.away_goals) == (5, 2)
    assert not m.went_to_penalties


def test_a_score_it_cannot_read_stays_unknown_rather_than_guessed():
    """Unknown is what lets the scheduler refuse to film it; a guess is a
    result nobody reported."""
    m = _cup("2 – 3 (aplazado)")
    assert m.is_finished
    assert m.home_goals is None and m.away_goals is None


def test_an_unplayed_match_carries_no_score():
    m = _cup("", state="Próximo")
    assert not m.is_finished
    assert m.home_goals is None and m.home_pens is None
