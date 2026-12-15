"""Elevens and substitutions, from the facts to the scenes.

The narrator is told both, the fact check has to accept them being told, and the
reel has to bring each up while the voice is on it.
"""

from agents.guardrail import facts_check
from pipeline.match_monitor import Goal, Lineup, Match, MissedPenalty, Player, Sub
from pipeline.narrator import _facts_block, _length_for, _max_tokens_for
from pipeline.scene_timeline import build, events_in_order


def _xi(team):
    return Lineup(team, [[Player(f"{team} {i}", number=str(i))] for i in range(1, 12)])


def _match(**kw):
    base = dict(
        goals=[Goal("Lamine Yamal", "Barcelona", "20", "Normal Goal"),
               Goal("Dani Olmo", "Barcelona", "70", "Normal Goal")],
        subs=[Sub("Dani Olmo", "Fermín López", "Barcelona", "62"),
              Sub("Iván Romero", "Roger Brugué", "Levante", "62")],
        home_lineup=_xi("Barcelona"), away_lineup=_xi("Levante"))
    return Match(1, "FT", "Barcelona", "Levante", 2, 0, **{**base, **kw})


def _cues(*sentences, words_per_second=3.0):
    out, t = [], 0.0
    for s in sentences:
        d = len(s.split()) / words_per_second
        out.append({"start": t, "end": t + d, "text": s})
        t += d + 0.2
    return out, t


TOLD = ("¡Partidazo en el Camp Nou entre el Barcelona y el Levante, qué noche de fútbol!",
        "Desde el primer balón se vio que iba a ser una noche larga para la visita en Barcelona.",
        "En el 20, Lamine Yamal se perfila y ¡GOOOL!",
        "Al 62 hay cambios: Dani Olmo entra por Fermín López, y en el Levante Iván Romero "
        "por Roger Brugué.",
        "Y en el 70 el recién entrado Dani Olmo define cruzado, ¡GOOOL!",
        "Termina dos a cero.", "¿Qué les pareció? ¡Comenten y síguenos!")


def test_the_reel_shows_both_elevens_then_follows_the_voice():
    """Elevens that are not read out: the voice was too long, or not in Spanish."""
    subs, total = _cues(*TOLD)
    scenes = build(_match(), subs, total)
    assert [s.kind for s in scenes] == ["hook", "lineup", "lineup", "goal", "sub", "goal",
                                        "final", "outro"]
    xi = scenes[1:3]
    assert [s.lineup.team for s in xi] == ["Barcelona", "Levante"]
    assert all(s.end - s.start >= 1.5 and s.named == [] for s in xi)
    assert scenes[3].start >= subs[2]["start"] - 0.5          # and the goal is not pushed
    change = scenes[4]
    assert subs[3]["start"] - 0.5 <= change.start <= subs[3]["start"] + 1.0
    assert change.score_before == (1, 0)
    # Olmo is named coming on and again scoring: the goal waits for the goal.
    assert scenes[5].start >= subs[4]["start"] - 0.5


def test_no_eleven_is_squeezed_in_front_of_an_immediate_goal():
    subs, total = _cues("En el 20, Lamine Yamal marca, ¡GOOOL!", *TOLD[3:])
    assert "lineup" not in [s.kind for s in build(_match(), subs, total)]


def test_a_change_the_voice_skips_never_cuts_into_a_goal():
    """With no room it is left out; a goal or a card never is."""
    subs, total = _cues(*TOLD[:3], TOLD[4], *TOLD[5:])
    scenes = build(_match(), subs, total)
    assert [s.kind for s in scenes if s.event is not None] == ["goal", "goal"]
    assert scenes[3].end - scenes[3].start >= 2.0


def test_a_change_the_voice_skips_waits_for_the_shout_of_the_goal_before_it():
    """A shout that closes a long sentence is still that goal's moment. The card
    of a change nobody mentions used to end the goal's scene before it, and the
    ball went in a second after the scene opened: Leão's 87th-minute goal for
    Portugal against Uzbekistan hit the net five seconds before "¡GOOOL!"."""
    long_goal = ("En el 20, Lamine Yamal recibe en la derecha, encara a su marcador, "
                 "se va hacia dentro, levanta la cabeza, amaga el centro y saca un "
                 "zurdazo al palo largo, ¡GOOOL!")
    subs, total = _cues(*TOLD[:2], long_goal, TOLD[4], *TOLD[5:])
    scenes = build(_match(), subs, total)
    goal = next(s for s in scenes if s.kind == "goal")
    assert goal.impact >= subs[2]["end"] - 1.0
    assert all(s.start >= goal.impact + 1.0 for s in scenes if s.kind == "sub")


def test_added_time_is_told_in_order():
    m = _match(goals=[Goal("A", "Barcelona", "45+2", "Normal Goal"),
                      Goal("B", "Barcelona", "90+6", "Normal Goal")],
               subs=[Sub("C", "D", "Levante", "45"), Sub("E", "F", "Levante", "90+1")],
               missed_pens=[MissedPenalty("G", "Levante", "90+3", "saved")])
    got = [(kind, ev.minute) for kind, ev in events_in_order(m)]
    # The change stamped 45 is the half-time one, after the goal in added time.
    assert got == [("goal", "45+2"), ("sub", "45"), ("sub", "90+1"), ("miss", "90+3"),
                   ("goal", "90+6")]


def test_only_a_whole_match_narration_is_given_the_changes():
    m = _match()
    facts = _facts_block(m, full=True)
    assert ("minute 62: SUBSTITUTION — Barcelona: Dani Olmo comes ON for Fermín López; "
            "Levante: Iván Romero comes ON for Roger Brugué") in facts
    assert "SUBSTITUTION" not in _facts_block(m)


def test_changes_do_not_stand_in_for_missing_goals():
    """A score, the changes and no scorer: the goals are unknown, not absent."""
    facts = _facts_block(_match(goals=[]), full=True)
    assert "No goal-scorer, minute or card detail is available" in facts
    assert "SUBSTITUTION" in facts


def test_the_changes_get_room_of_their_own():
    quiet = _match(subs=[])
    assert _length_for(_match(), "full").startswith(_length_for(quiet, "full"))
    assert "1 short clause for the substitutions" in _length_for(_match(), "full")
    assert _max_tokens_for(_match(), "full") > _max_tokens_for(quiet, "full")
    assert _length_for(_match(), "digest_short") == _length_for(quiet, "digest_short")


def test_the_fact_check_accepts_them_being_told():
    assert facts_check(_match(venue="Camp Nou"), " ".join(TOLD)) == {"ok": True, "issues": []}


def test_a_coach_is_still_an_invention():
    text = " ".join(TOLD) + " Gran noche del equipo dirigido por Carlo Ancelotti."
    assert not facts_check(_match(venue="Camp Nou"), text)["ok"]


def test_a_starter_the_narrator_was_never_given_is_still_an_invention():
    """The reel reads the elevens out itself, after the check: a starter named in
    the model's own words came from nowhere ("Ramy Rabia salva un punto", for an
    Egypt 1-1 Iran in which he did nothing)."""
    xi = Lineup("Barcelona", [[Player("Ronald Araujo", number="4")]])
    text = " ".join(TOLD) + " Partidazo también de Ronald Araujo atrás."
    assert not facts_check(_match(venue="Camp Nou", home_lineup=xi), text)["ok"]
