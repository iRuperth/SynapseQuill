"""What a narration may not add to the facts.

Every case is a sentence that went out, or nearly did, on 15 December 2026 and
that the LLM judge passed: a corner for a free kick, a VAR review nobody
reported, minutes counted from the wrong event, a minute said twice, and a
sentence cut off mid-air.
"""

from agents.guardrail import facts_check
from pipeline.match_monitor import Card, Goal, Match

JESUS = ("Goal! Real Zaragoza 0, Barcelona 3. Gabriel Jesus (Barcelona) header from the centre "
         "of the box to the bottom left corner. Assisted by João Cancelo with a cross "
         "following a set piece situation.")
FIDALGO = ("Goal! Zamora CF 0, Real Betis 1. Álvaro Fidalgo (Real Betis) right footed shot from "
           "very close range to the bottom right corner. Assisted by Marc Bartra following a "
           "corner.")


def _barca(**kw):
    return Match(1, "FT", "Real Zaragoza", "Barcelona", 0, 1, **{**dict(
        goals=[Goal("Gabriel Jesus", "Barcelona", "42", "Normal Goal", description=JESUS)],
        cards=[Card("Yussif Saidu", "Real Zaragoza", "10", "Yellow"),
               Card("Diego González", "Real Zaragoza", "43", "Yellow"),
               Card("João Cancelo", "Barcelona", "66", "Red")]), **kw})


def _betis():
    return Match(2, "FT", "Zamora CF", "Real Betis", 0, 1, goals=[
        Goal("Álvaro Fidalgo", "Real Betis", "33", "Normal Goal", description=FIDALGO)])


OPEN = "¡Qué noche de Copa en el Ibercaja Estadio entre el Real Zaragoza y el Barcelona! "
CLOSE = " Y termina 0-1 a favor del Barcelona."


def _issues(m, text):
    return facts_check(m, text)["issues"]


def test_a_free_kick_is_not_a_corner():
    told = (OPEN + "Al minuto 42, Jesús vuelve a aparecer: tras un tiro de esquina, recibe "
            "otro centro de Cancelo y, de cabeza, la manda al rincón inferior izquierdo, "
            "¡GOOOL!" + CLOSE)
    assert any("not from a corner" in i for i in _issues(_barca(), told))
    right = told.replace("tras un tiro de esquina", "en una jugada a balón parado")
    assert not any("corner" in i for i in _issues(_barca(), right))


def test_a_corner_that_was_one_is_told_freely():
    told = ("¡Partidazo en Zamora! Al minuto 33, tras un córner, Marc Bartra la pone y "
            "Álvaro Fidalgo remata a quemarropa con la derecha al rincón inferior derecho, "
            "¡GOOOL! Y termina 0-1 para el Betis.")
    assert not any("corner" in i for i in _issues(_betis(), told))


def test_a_var_review_nobody_reported_is_an_invention():
    told = (OPEN + "Al minuto 66 el VAR revisa y el árbitro muestra la roja a João Cancelo."
            + CLOSE)
    assert any("VAR" in i for i in _issues(_barca(goals=[]), told.replace(CLOSE, "")))
    noted = _barca(goals=[], notes=["66 · VAR Decision: Red card João Cancelo (Barcelona)."])
    assert not any("VAR" in i for i in _issues(noted, told.replace(CLOSE, "")))


def test_a_minute_counted_from_another_event_is_refused():
    told = (OPEN + "Al minuto 10, amarilla para Yussif Saidu. Tres minutos después, al 42, "
            "Gabriel Jesus cabecea al rincón inferior izquierdo en una jugada a balón "
            "parado, ¡GOOOL!" + CLOSE)
    assert any("tres minutos despues" in i for i in _issues(_barca(), told))


def test_a_minute_said_before_its_event_is_said_twice():
    told = ("¡Qué duelo en Zamora! Desde el minuto 33, el equipo verdiblanco tomó las riendas. "
            "Al minuto 33, tras un córner, Marc Bartra la pone y Álvaro Fidalgo remata con "
            "la derecha a quemarropa al rincón inferior derecho, ¡GOOOL! Y termina 0-1.")
    assert any("33' is said before its event" in i for i in _issues(_betis(), told))
    once = told.replace("Desde el minuto 33, el", "El")
    assert not any("before its event" in i for i in _issues(_betis(), once))


def test_a_sentence_cut_off_is_refused_and_a_pause_is_not():
    told = (OPEN + "Al minuto 43 Diego González ve la amarilla. El árbitro muestra la "
            "amarilla a… Y termina 0-1.")
    assert any("unfinished" in i for i in _issues(_barca(goals=[]), told))
    paused = OPEN + "Al minuto 43 Diego González se lanza y… ¡amarilla! Y termina 0-1."
    assert not any("unfinished" in i for i in _issues(_barca(goals=[]), paused))


def test_a_title_and_description_are_not_held_to_a_narrations_rules():
    text = "Victoria del Barcelona 1-0. Tres minutos después de la roja, el VAR revisó…"
    got = facts_check(_barca(goals=[]), text, ordered_score=False, summary=True)["issues"]
    assert not any(w in i for i in got for w in ("VAR", "counts from", "unfinished"))


def test_a_minute_counted_right_is_left_alone():
    m = _barca(goals=[Goal("Gabriel Jesus", "Barcelona", "7", "Normal Goal")], cards=[
        Card("Yussif Saidu", "Real Zaragoza", "10", "Yellow")])
    told = (OPEN + "Al minuto 7, Gabriel Jesus cabecea y ¡GOOOL! Tres minutos después, "
            "Yussif Saidu ve la amarilla." + CLOSE)
    assert not any("counts" in i or "makes" in i for i in _issues(m, told))


def test_a_scorer_of_two_is_read_where_each_goal_is_told():
    """Dembélé's first against Slovan came from a corner, his second did not."""
    first = Goal("Ousmane Dembélé", "PSG", "17", "Normal Goal",
                 description="Goal! Ousmane Dembélé (PSG) left footed shot from the centre of "
                             "the box to the bottom right corner following a corner.")
    second = Goal("Ousmane Dembélé", "PSG", "23", "Normal Goal",
                  description="Goal! Ousmane Dembélé (PSG) header from very close range to "
                              "the bottom left corner.")
    m = Match(3, "FT", "PSG", "Slovan", 2, 0, goals=[first, second])
    told = ("¡Noche de Champions en París! Al minuto 17, tras un córner, Ousmane Dembélé "
            "dispara de zurda, ¡GOOOL! Al 23, Dembélé repite de cabeza, ¡GOOOL! Termina 2-0.")
    assert not any("corner" in i for i in _issues(m, told))


def test_a_minute_said_once_to_open_its_own_goal_is_not_anticipation():
    told = ("¡Qué duelo en Zamora! ¡Y al minuto 33, GOOOL del Betis! Álvaro Fidalgo "
            "remata a quemarropa con la derecha al rincón inferior derecho tras un córner. "
            "Y termina 0-1.")
    assert not any("before its event" in i for i in _issues(_betis(), told))


def test_a_hat_trick_needs_three_goals_by_one_player():
    """Gabriel Jesus scored two of Barcelona's three at Zaragoza."""
    m = Match(4, "FT", "Real Zaragoza", "Barcelona", 0, 3, goals=[
        Goal("Gabriel Jesus", "Barcelona", "7", "Normal Goal"),
        Goal("Karim Adeyemi", "Barcelona", "12", "Normal Goal"),
        Goal("Gabriel Jesus", "Barcelona", "42", "Normal Goal")])
    told = (OPEN + "Al 42, Gabriel Jesus cabecea al rincón, ¡GOOOL!, completando el "
            "hat-trick. Y termina 0-3.")
    assert any("hat-trick" in i for i in _issues(m, told))
    assert not any("needs" in i for i in _issues(m, told.replace("el hat-trick", "su doblete")))
    title = "Hat-trick de Gabriel Jesus, Barcelona 3-0 Real Zaragoza"
    assert any("hat-trick" in i for i in
               facts_check(m, title, ordered_score=False, summary=True)["issues"])
