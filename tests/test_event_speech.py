"""The bookings and the changes, read out where they happened.

The narrator tells the goals; what is written from the data goes in between its
sentences, in the order of play, so a reel never tells the 64th minute after
the 67th.
"""

import re

from pipeline.event_speech import with_events
from pipeline.match_monitor import Card, Goal, Match, MissedPenalty, Sub

NARRATED = ("En el 5 golpea primero el Real Madrid: Denzel Dumfries define con la zurda, "
            "¡GOOOL!\n\n"
            "Minuto 63, Endrick asiste y Carlos Espí la clava en la escuadra, ¡GOOOL! Ya son "
            "dos.\n\n"
            "Llega el 74 y Vinícius Júnior la cruza con la derecha, ¡GOOOL!\n\n"
            "Final del partido: Real Ávila 0-3 Real Madrid.")


def _match(**kw):
    return Match("copa-1", "FT", "Real Ávila", "Real Madrid", 0, 3, **{**dict(
        goals=[Goal("Denzel Dumfries", "Real Madrid", "5", "Normal Goal", seq=1),
               Goal("Carlos Espí", "Real Madrid", "63", "Normal Goal", seq=4),
               Goal("Vinícius Júnior", "Real Madrid", "74", "Normal Goal", seq=6)],
        cards=[Card("Óscar De Frutos", "Real Ávila", "30", "Yellow", "a bad foul", seq=2),
               Card("Boubacar Bonfing Diallo", "Real Ávila", "57", "Yellow", "a bad foul",
                    seq=3)],
        subs=[Sub("Antonio Rüdiger", "Aurélien Tchouaméni", "Real Madrid", "45"),
              Sub("Bernardo Silva", "Thiago Pitarch", "Real Madrid", "64"),
              Sub("Bless Aniekan", "Diego González", "Real Ávila", "78"),
              Sub("Carlos Luengo", "Óscar De Frutos", "Real Ávila", "79")]), **kw})


def _at(told: str, *needles: str) -> int:
    """Where the sentence holding every needle starts."""
    return next(m.start() for m in re.finditer(r"[^.!?]+[.!?]+", told)
                if all(n in m.group() for n in needles))


def test_everything_is_told_in_the_order_it_happened():
    told = with_events(NARRATED, _match())
    order = [_at(told, "En el 5"), _at(told, "De Frutos", "amarilla"), _at(told, "Rüdiger"),
             _at(told, "Diallo"), _at(told, "Minuto 63"), _at(told, "Bernardo Silva"),
             _at(told, "Llega el 74"), _at(told, "Aniekan"), _at(told, "Luengo"),
             _at(told, "Final del partido")]
    assert order == sorted(order)


def test_what_the_narrator_wrote_is_left_as_it_was():
    told = with_events(NARRATED, _match())
    for name in ("De Frutos ve", "para Óscar De Frutos", "Rüdiger", "Diallo", "Bernardo Silva",
                 "Aniekan", "Luengo"):
        for m in list(re.finditer(r"[^.!?\n]+[.!?]+ ?", told)):
            if name in m.group() and ("amarilla" in m.group().lower() or "entra" in m.group()):
                told = told.replace(m.group(), "", 1)
    assert told == NARRATED


def test_bookings_in_a_row_are_one_sentence_unless_a_change_comes_between():
    """A change between two bookings keeps them apart while it is read out —
    told together they would put the 45th minute after the 57th."""
    told = with_events(NARRATED, _match())
    assert "Amarillas para" not in told and "amarillas seguidas" not in told
    quiet = with_events(NARRATED, _match(), changes=False)
    both = quiet[_at(quiet, "De Frutos"):quiet.index("Minuto 63")]
    assert "marillas" in both and both.strip().endswith("las dos por falta.")
    assert "Óscar De Frutos en el 30" in both and "Boubacar Bonfing Diallo en el 57" in both
    assert "entra" not in quiet


def test_a_booking_before_a_goal_of_its_minute_is_told_before_it():
    """The provider's own order of play decides: a booking it places before the
    goal of the same minute is the foul the goal came from."""
    goal = Goal("Hugo Duro", "Valencia", "58", "Normal Goal", seq=10)
    before = Card("Javi Gómez", "Sant Andreu", "58", "Yellow", "a bad foul", seq=9)
    after = Card("Hugo Duro", "Valencia", "58", "Yellow", "excessive celebration", seq=11)
    m = Match(2, "FT", "Sant Andreu", "Valencia", 0, 1, goals=[goal], cards=[before, after])
    told = with_events("En el 58, Hugo Duro la empuja, ¡GOOOL! Y termina 0-1.", m)
    assert _at(told, "Javi Gómez") < _at(told, "la empuja") < _at(told, "celebración")


def test_a_booking_the_script_already_tells_is_not_read_again():
    script = ("En el 5 marca Denzel Dumfries, ¡GOOOL! Al 30, Óscar De Frutos ve la amarilla "
              "por una falta. Y termina 0-3.")
    told = with_events(script, _match(subs=[]))
    assert told.count("De Frutos") == 1 and told.count("Diallo") == 1


def test_a_script_with_no_minute_takes_them_before_its_closing():
    m = Match(3, "FT", "Getafe", "Osasuna", 0, 0,
              cards=[Card("Djené", "Getafe", "40", "Yellow"),
                     Card("Lucas Torró", "Osasuna", "88", "Red")])
    told = with_events("Resumen del partido.\n\nNo hubo goles.\n\nPitido final: 0-0.", m)
    assert told.index("No hubo goles") < told.index("Djené") < told.index("Lucas Torró") \
        < told.index("Pitido final")
    assert "Osasuna se queda con diez." in told


def test_a_penalty_that_was_missed_keeps_its_place_too():
    miss = MissedPenalty("Pepelu", "Valencia", "58", "woodwork", seq=5)
    card = Card("Javi Gómez", "Sant Andreu", "57", "Yellow", seq=4)
    m = Match(4, "FT", "Sant Andreu", "Valencia", 0, 0, missed_pens=[miss], cards=[card])
    told = with_events("Ya en el 58, penalti: lo lanza Pepelu y ¡al larguero! Y termina 0-0.", m)
    assert told.index("Javi Gómez") < told.index("Ya en el 58")


def test_a_reel_that_runs_long_keeps_the_sendings_off_and_drops_the_yellow_cards():
    m = _match(cards=[Card("Óscar De Frutos", "Real Ávila", "30", "Yellow", "a bad foul", seq=2),
                      Card("Boubacar Bonfing Diallo", "Real Ávila", "57", "Red",
                           "violent conduct", seq=3)])
    told = with_events(NARRATED, m, yellows=False)
    assert "De Frutos" not in told.split("Carlos Luengo")[0]
    assert "amarilla" not in told.lower()
    assert _at(told, "Dumfries") < _at(told, "expulsado", "Diallo") < _at(told, "Espí")
    assert "El Real Ávila se queda con diez" in told
    # ... and the changes are still read where they happened.
    assert _at(told, "Diallo") < _at(told, "Bernardo Silva")
