"""The substitutions, read out from the data.

Told by the model, one was backwards in each of three narrations of Zamora CF
0-3 Real Betis — "Isaiah Navarro deja su sitio a Carlos Ramos Blanco", then
"cambia a Mauro Costa por Izan Yurrieta", both for the man coming on — and the
judge let every one through. Built from the data, the man coming on is always
the one after "entra".
"""

import re

from pipeline.change_speech import change_sentence, spoken_names, with_changes
from pipeline.lineups import changes
from pipeline.match_monitor import Card, Goal, Lineup, Match, Player, Sub

SUBS = [Sub("Iker Vadillo", "Pau Sans", "Real Zaragoza", "45"),
        Sub("Diego Monzón", "Peter Ademo", "Real Zaragoza", "45"),
        Sub("Anthony Gordon", "Karim Adeyemi", "Barcelona", "45"),
        Sub("Edu Espiau", "Hugo Pinilla", "Real Zaragoza", "60"),
        Sub("Rubén Díez Adán", "Jaime Tobajas", "Real Zaragoza", "60"),
        Sub("Gerard Martín", "Gavi", "Barcelona", "74", injury=True),
        Sub("Fermín López", "Alejandro Balde", "Barcelona", "83")]


def _match(subs=SUBS, **kw):
    return Match(1, "FT", "Real Zaragoza", "Barcelona", 0, 3, subs=list(subs), **{**dict(
        goals=[Goal("Gabriel Jesus", "Barcelona", "42", "Normal Goal")],
        cards=[Card("Jaime Tobajas", "Real Zaragoza", "48", "Yellow"),
               Card("Iker Vadillo", "Real Zaragoza", "69", "Yellow")]), **kw})


SCRIPT = ("¡Qué noche en el Ibercaja Estadio!\n\n"
          "Al minuto 42, Gabriel Jesus cabecea al rincón, ¡GOOOL! 0-3.\n\n"
          "Al minuto 48, Jaime Tobajas ve la amarilla. "
          "En el 69, amarilla para Iker Vadillo.\n\n"
          "Y termina 0-3 a favor del Barcelona. ¿Qué les pareció? ¡Síguenos!")


def _change(told: str, minute: str) -> str:
    """The sentence that tells the changes of a minute."""
    return next(s for s in re.split(r"(?<=[.!?])\s+", told)
                if re.search(r"\bentran?\b", s) and re.search(rf"\b{minute}\b", s))


def test_each_minute_is_one_sentence_with_the_man_coming_on_first():
    told = with_changes(SCRIPT, _match())
    assert _change(told, "45").endswith(
        "se mueven los dos banquillos: en el Real Zaragoza entran Iker Vadillo por Pau Sans y "
        "Diego Monzón por Peter Ademo; en el Barcelona entra Anthony Gordon por Karim Adeyemi.")
    assert "oble cambio en el Real Zaragoza" in _change(told, "60")
    assert _change(told, "60").endswith(
        ": entran Edu Espiau por Hugo Pinilla y Rubén Díez Adán por Jaime Tobajas.")
    assert _change(told, "74").endswith("entra Gerard Martín por Gavi, que se marcha lesionado.")


def test_the_changes_land_between_the_events_in_the_order_they_happened():
    told = with_changes(SCRIPT, _match())
    order = [told.index(s) for s in (
        "Al minuto 42", _change(told, "45"), "Al minuto 48", _change(told, "60"), "En el 69",
        _change(told, "74"), _change(told, "83"), "Y termina 0-3")]
    assert order == sorted(order)


def test_the_script_around_them_is_left_as_it_was():
    told = with_changes(SCRIPT, _match())
    for minute in ("45", "60", "74", "83"):
        told = told.replace(_change(told, minute) + " ", "")
    assert told == SCRIPT


def test_a_run_of_changes_is_not_cut_from_one_mould():
    """Real Ávila 1-3 Real Madrid: "Al 77, doble cambio… Al 78, cambio… Al 79,
    cambio… Al 86, cambio…", four sentences with one opening."""
    told = with_changes(SCRIPT, _match())
    openings = [_change(told, m).split(":")[0] for m in ("45", "60", "74", "83")]
    assert len({re.sub(r"\d+", "N", o).split(" en el Real")[0].split(" en el Bar")[0]
                for o in openings}) >= 3
    # Two in a row for one side: the second says so.
    assert _change(told, "83").startswith("Y en el 83, otro cambio en el Barcelona: entra")


def test_every_shape_keeps_the_minute_and_who_comes_on():
    for c in changes(_match()):
        for shape in range(4):
            said = change_sentence(c, shape=shape)
            assert re.search(rf"\b{c.minute}\b", said) and said.endswith(".")
            for s in c.subs:
                assert re.search(rf"entran? .*{s.on} por {s.off}", said)


def test_the_players_go_by_the_name_on_their_shirt():
    """As in the elevens. Two of one squad who would be called alike keep their
    full names, and so does whoever no line-up lists."""
    def side(team, *names):
        squad = [Player(n, n.split()[-1]) for n in names]
        return Lineup(team, [[p] for p in squad[:1]], bench=squad[1:])
    m = _match(subs=[Sub("Antonio Rüdiger", "Aurélien Tchouaméni", "Barcelona", "46"),
                     Sub("Pablo García", "Unai García", "Real Zaragoza", "70"),
                     Sub("Nobody Listed", "Iker Vadillo", "Real Zaragoza", "80")],
               home_lineup=side("Real Zaragoza", "Unai García", "Pablo García", "Iker Vadillo"),
               away_lineup=side("Barcelona", "Aurélien Tchouaméni", "Antonio Rüdiger"))
    assert spoken_names(m)["Antonio Rüdiger"] == "Rüdiger"
    told = with_changes(SCRIPT, m)
    assert "entra Rüdiger por Tchouaméni." in told
    assert "entra Pablo García por Unai García." in told
    assert "entra Nobody Listed por Vadillo." in told


def test_a_goal_shout_is_never_split_from_its_goal():
    late = [Sub("Fermín López", "Alejandro Balde", "Barcelona", "88")]
    script = ("¡Partidazo!\n\nAl minuto 86, Iker Losada dispara y ¡GOOOL! 0-3. ¡QUÉ GOLAZO!\n\n"
              "Y termina 0-3. ¿Qué les pareció?")
    told = with_changes(script, _match(late))
    assert "¡QUÉ GOLAZO!\n\n" + _change(told, "88") + " Y termina 0-3." in told


def test_a_sentence_that_goes_on_after_the_shout_is_not_cut_in_two():
    """Real Ávila 1-3 Real Madrid was heard as "…a la esquina superior derecha,
    ¡GOOOL! Al 64, cambio en el Real Madrid: entra Bernardo Silva por Thiago
    Pitarch. y el marcador queda 0-2." The shout ends in "!", the sentence does
    not; and the "2." of a score is not an initial, so the sentence after it is
    one of its own, with its own minute."""
    script = ("Al minuto 63 Carlos Espí la coloca en la esquina superior derecha, ¡GOOOL! "
              "y el marcador queda 0-2. \n\nAl minuto 67 Carlos Espí cabecea al palo. "
              "\n\nY termina 0-3.")
    m = _match([Sub("Bernardo Silva", "Thiago Pitarch", "Barcelona", "64"),
                Sub("Luis Forcen", "Mamadou Sarr", "Real Zaragoza", "69")], cards=[])
    told = with_changes(script, m)
    assert "¡GOOOL! y el marcador queda 0-2. \n\n" + _change(told, "64") in told
    assert told.index(_change(told, "64")) < told.index("Al minuto 67") \
        < told.index(_change(told, "69")) < told.index("Y termina")


def test_no_changes_no_change():
    assert with_changes(SCRIPT, _match(subs=[])) == SCRIPT


def test_a_script_with_no_minute_takes_them_before_its_closing():
    """A goalless draw gives the narrator nothing to time."""
    told = with_changes("Sin goles en La Romareda. Final del partido: 0-0.",
                        _match(SUBS[-1:], goals=[], cards=[]))
    assert told == ("Sin goles en La Romareda. " + _change(told, "83")
                    + " Final del partido: 0-0.")
