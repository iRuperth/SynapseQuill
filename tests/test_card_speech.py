"""The bookings, read out from the data.

A booking is who, when, which colour and why. Told by the model they came out
as a list ("Al minuto 35 X se lleva la tarjeta amarilla por una falta. Al
minuto 44 Y recibe la tarjeta amarilla por una falta."), now and then in the
wrong colour or with a reason nobody gave.
"""

import re

import pytest

from pipeline.card_speech import red_sentence, runs, yellow_sentence
from pipeline.match_monitor import Card, Lineup, Match, Player, Sub


def _match(cards, **kw):
    return Match(1, "FT", "Ajax Amsterdam", "Getafe", 1, 2, cards=list(cards), **kw)


FOUL = Card("Mario Martín", "Getafe", "25", "Yellow", "a bad foul on Thilo Kehrer")
PLAIN = Card("Abdel Abqar", "Getafe", "28", "Yellow", "a bad foul")
BARE = Card("Lucas Rosa", "Ajax Amsterdam", "90+2", "Yellow")
RED = Card("Tolu Arokodare", "Ajax Amsterdam", "5", "Red", "violent conduct")


@pytest.mark.parametrize("shape", range(4))
def test_one_booking_is_who_when_the_colour_and_why(shape):
    said = yellow_sentence([FOUL], shape)
    assert "Mario Martín" in said and "amarilla" in said.lower()
    assert re.search(r"\b25\b", said) and "por una falta sobre Thilo Kehrer" in said
    assert said.count("amarilla") + said.count("Amarilla") == 1 and said.endswith(".")


def test_a_reason_that_was_not_given_is_not_said():
    said = yellow_sentence([BARE], 0)
    assert said == "Al 90+2, amarilla para Lucas Rosa."
    odd = Card("X", "Getafe", "10", "Yellow", "a reason nobody has seen before")
    assert yellow_sentence([odd], 0) == "Al 10, amarilla para X."
    assert yellow_sentence([Card("X", "Getafe", "10", "Yellow", "handball")], 1) == \
        "En el 10, X ve la amarilla por mano."


def test_four_ways_of_telling_one_so_a_reel_does_not_repeat_itself():
    assert len({yellow_sentence([PLAIN], shape) for shape in range(4)}) == 4


def test_a_run_is_told_in_one_breath_each_with_its_minute():
    said = yellow_sentence([FOUL, PLAIN], 0)
    assert said == ("Amarillas para Mario Martín en el 25 por una falta sobre Thilo Kehrer "
                    "y para Abdel Abqar en el 28 por una falta.")
    three = [PLAIN, Card("B", "Getafe", "31", "Yellow", "a bad foul"),
             Card("C", "Ajax Amsterdam", "40", "Yellow", "a bad foul")]
    assert yellow_sentence(three, 0) == ("Tres amarillas seguidas: Abdel Abqar en el 28, B en "
                                         "el 31 y C en el 40, todas por falta.")
    assert yellow_sentence(three[:2], 0).endswith("y para B en el 31, las dos por falta.")


def test_two_in_one_minute_say_it_once():
    both = [BARE, Card("Enes Ünal", "Getafe", "90+2", "Yellow")]
    assert yellow_sentence(both, 0) == "Amarillas en el 90+2 para Lucas Rosa y Enes Ünal."


def test_runs_keep_a_red_on_its_own_and_split_long_ones_evenly():
    y = [Card(f"P{i}", "Getafe", str(10 + i), "Yellow") for i in range(5)]
    assert [len(r) for r in runs(y)] == [3, 2]
    assert [len(r) for r in runs(y[:4])] == [2, 2]
    assert [[c.player for c in r] for r in runs([y[0], RED, y[1], y[2]])] == [
        ["P0"], ["Tolu Arokodare"], ["P1", "P2"]]


def test_a_sending_off_says_what_it_leaves_his_side_with():
    m = _match([RED])
    assert red_sentence(m, RED, 0) == ("Al 5, ¡roja directa para Tolu Arokodare por conducta "
                                       "violenta! El Ajax Amsterdam se queda con diez.")
    assert red_sentence(m, RED, 1) == ("En el 5, ¡expulsado Tolu Arokodare! Roja directa por "
                                       "conducta violenta. El Ajax Amsterdam se queda con diez.")


def test_the_second_man_off_leaves_nine():
    """The count is the data's, not anybody's arithmetic: "10 hombres" was said
    after two sendings-off."""
    later = Card("Jorrel Hato", "Ajax Amsterdam", "70", "Red")
    other = Card("Djené", "Getafe", "60", "Red")
    m = _match([RED, other, later])
    assert red_sentence(m, later, 0).endswith("El Ajax Amsterdam se queda con nueve.")
    assert red_sentence(m, other, 0).endswith("El Getafe se queda con diez.")


def test_a_second_booking_is_told_as_one():
    second = Card("Aleix Febas", "Getafe", "90+4", "Red", second_yellow=True)
    assert red_sentence(_match([second]), second, 0) == (
        "Al 90+4, segunda amarilla para Aleix Febas: ¡expulsado! El Getafe se queda con diez.")
    # A source that does not flag it still lists the first booking.
    first = Card("Aleix Febas", "Getafe", "30", "Yellow")
    unflagged = Card("Aleix Febas", "Getafe", "80", "Red")
    assert "segunda amarilla" in red_sentence(_match([first, unflagged]), unflagged, 0)


def test_a_card_the_var_turned_red_says_so():
    m = _match([RED], notes=["5 · VAR Decision: Card upgraded Tolu Arokodare (Ajax)."])
    assert red_sentence(m, RED, 0).startswith(
        "Al 5, tras la revisión del VAR, ¡roja directa para Tolu Arokodare")


def test_a_red_shown_to_the_bench_takes_nobody_off_the_pitch():
    xi = Lineup("Ajax Amsterdam", [[Player(f"A{i}")] for i in range(11)],
                bench=[Player("Tolu Arokodare")])
    assert red_sentence(_match([RED], home_lineup=xi), RED, 0) == (
        "Al 5, ¡roja directa para Tolu Arokodare por conducta violenta!")
    on = _match([RED], home_lineup=xi,
                subs=[Sub("Tolu Arokodare", "A3", "Ajax Amsterdam", "2")])
    assert red_sentence(on, RED, 0).endswith("se queda con diez.")
