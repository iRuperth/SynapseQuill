"""The substitutions, read out from the data.

Told by the model, one was backwards in each of three narrations of Zamora CF
0-3 Real Betis — "Isaiah Navarro deja su sitio a Carlos Ramos Blanco", then
"cambia a Mauro Costa por Izan Yurrieta", both for the man coming on — and the
judge let every one through. Built from the data, the man coming on is always
the one after "entra".
"""

from pipeline.change_speech import with_changes
from pipeline.match_monitor import Card, Goal, Match, Sub

SUBS = [Sub("Iker Vadillo", "Pau Sans", "Real Zaragoza", "45"),
        Sub("Diego Monzón", "Peter Ademo", "Real Zaragoza", "45"),
        Sub("Anthony Gordon", "Karim Adeyemi", "Barcelona", "45"),
        Sub("Edu Espiau", "Hugo Pinilla", "Real Zaragoza", "60"),
        Sub("Rubén Díez Adán", "Jaime Tobajas", "Real Zaragoza", "60"),
        Sub("Gerard Martín", "Gavi", "Barcelona", "74", injury=True),
        Sub("Fermín López", "Alejandro Balde", "Barcelona", "83")]


def _match(subs=SUBS):
    return Match(1, "FT", "Real Zaragoza", "Barcelona", 0, 3, subs=list(subs),
                 goals=[Goal("Gabriel Jesus", "Barcelona", "42", "Normal Goal")],
                 cards=[Card("Jaime Tobajas", "Real Zaragoza", "48", "Yellow"),
                        Card("Iker Vadillo", "Real Zaragoza", "69", "Yellow")])


SCRIPT = ("¡Qué noche en el Ibercaja Estadio!\n\n"
          "Al minuto 42, Gabriel Jesus cabecea al rincón, ¡GOOOL! 0-3.\n\n"
          "Al minuto 48, Jaime Tobajas ve la amarilla. "
          "En el 69, amarilla para Iker Vadillo.\n\n"
          "Y termina 0-3 a favor del Barcelona. ¿Qué les pareció? ¡Síguenos!")


def test_each_minute_is_one_sentence_with_the_man_coming_on_first():
    told = with_changes(SCRIPT, _match())
    assert ("Al 45, se mueven los dos banquillos: en el Real Zaragoza entran Iker Vadillo "
            "por Pau Sans y Diego Monzón por Peter Ademo; en el Barcelona entra Anthony "
            "Gordon por Karim Adeyemi.") in told
    assert ("Al 60, doble cambio en el Real Zaragoza: entran Edu Espiau por Hugo Pinilla "
            "y Rubén Díez Adán por Jaime Tobajas.") in told
    assert "entra Gerard Martín por Gavi, que se marcha lesionado." in told


def test_the_changes_land_between_the_events_in_the_order_they_happened():
    told = with_changes(SCRIPT, _match())
    order = [told.index(s) for s in ("Al minuto 42", "Al 45,", "Al minuto 48", "Al 60,",
                                     "En el 69", "Al 74,", "Al 83,", "Y termina 0-3")]
    assert order == sorted(order)


def test_the_script_around_them_is_left_as_it_was():
    told = with_changes(SCRIPT, _match())
    for sub in ("Al 45,", "Al 60,", "Al 74,", "Al 83,"):
        start = told.index(sub)
        told = told[:start] + told[told.index(". ", start) + 2:]
    assert told == SCRIPT


def test_a_goal_shout_is_never_split_from_its_goal():
    late = [Sub("Fermín López", "Alejandro Balde", "Barcelona", "88")]
    script = ("¡Partidazo!\n\nAl minuto 86, Iker Losada dispara y ¡GOOOL! 0-3. ¡QUÉ GOLAZO!\n\n"
              "Y termina 0-3. ¿Qué les pareció?")
    told = with_changes(script, _match(late))
    assert "¡QUÉ GOLAZO!\n\nAl 88, cambio en el Barcelona" in told


def test_no_changes_no_minutes_no_change():
    assert with_changes(SCRIPT, _match(subs=[])) == SCRIPT
    assert with_changes("¡Victoria! Termina 2-0.", _match()) == "¡Victoria! Termina 2-0."
