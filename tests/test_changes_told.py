"""Elevens and substitutions, from the facts to the scenes.

The narrator is told both, the fact check has to accept them being told, and the
reel has to bring each up while the voice is on it.
"""

from agents.guardrail import facts_check
from pipeline.match_monitor import Goal, Lineup, Match, MissedPenalty, Player, Sub
from pipeline.narrator import _facts_block, _length_for, _max_tokens_for
from pipeline.scene_timeline import build, events_in_order


def _xi(team, formation=""):
    return Lineup(team, [[Player(f"{team} {i}", number=str(i))] for i in range(1, 12)],
                  formation=formation)


def _match(**kw):
    base = dict(
        goals=[Goal("Lamine Yamal", "Barcelona", "20", "Normal Goal"),
               Goal("Dani Olmo", "Barcelona", "70", "Normal Goal")],
        subs=[Sub("Dani Olmo", "Fermín López", "Barcelona", "62"),
              Sub("Iván Romero", "Roger Brugué", "Levante", "62")],
        home_lineup=_xi("Barcelona", "4-3-3"), away_lineup=_xi("Levante", "4-4-2"))
    return Match(1, "FT", "Barcelona", "Levante", 2, 0, **{**base, **kw})


def _cues(*sentences, words_per_second=3.0):
    out, t = [], 0.0
    for s in sentences:
        d = len(s.split()) / words_per_second
        out.append({"start": t, "end": t + d, "text": s})
        t += d + 0.2
    return out, t


TOLD = ("¡Partidazo en el Camp Nou entre el Barcelona y el Levante, qué noche de fútbol!",
        "Así salieron los dos onces: el Barcelona con un cuatro tres tres y el Levante con "
        "un cuatro cuatro dos.",
        "En el 20, Lamine Yamal se perfila y ¡GOOOL!",
        "Al 62 hay cambios: Dani Olmo entra por Fermín López, y en el Levante Iván Romero "
        "por Roger Brugué.",
        "Y en el 70 el recién entrado Dani Olmo define cruzado, ¡GOOOL!",
        "Termina dos a cero.", "¿Qué les pareció? ¡Comenten y síguenos!")


def test_the_reel_shows_both_elevens_then_follows_the_voice():
    subs, total = _cues(*TOLD)
    scenes = build(_match(), subs, total)
    assert [s.kind for s in scenes] == ["hook", "lineup", "lineup", "goal", "sub", "goal",
                                        "final", "outro"]
    assert [s.lineup.team for s in scenes if s.kind == "lineup"] == ["Barcelona", "Levante"]
    assert abs(scenes[1].start - subs[1]["start"]) < 0.6      # as the voice turns to them
    change = scenes[4]
    assert subs[3]["start"] - 0.5 <= change.start <= subs[3]["start"] + 1.0
    assert change.score_before == (1, 0)
    # Olmo is named coming on and again scoring: the goal waits for the goal.
    assert scenes[5].start >= subs[4]["start"] - 0.5


def test_the_elevens_come_up_even_when_the_voice_skips_them():
    subs, total = _cues(TOLD[0] + " Una noche que se recordará mucho tiempo en la ciudad.",
                        *TOLD[2:])
    scenes = build(_match(), subs, total)
    xi = [s for s in scenes if s.kind == "lineup"]
    assert len(xi) == 2 and all(s.end - s.start >= 1.5 for s in xi)
    assert scenes[3].start >= subs[1]["start"] - 0.5          # and the goal is not pushed


def test_no_eleven_is_squeezed_in_front_of_an_immediate_goal():
    subs, total = _cues("En el 20, Lamine Yamal marca, ¡GOOOL!", *TOLD[3:])
    assert "lineup" not in [s.kind for s in build(_match(), subs, total)]


def test_a_change_the_voice_skips_never_cuts_into_a_goal():
    """With no room it is left out; a goal or a card never is."""
    subs, total = _cues(*TOLD[:3], TOLD[4], *TOLD[5:])
    scenes = build(_match(), subs, total)
    assert [s.kind for s in scenes if s.event is not None] == ["goal", "goal"]
    assert scenes[3].end - scenes[3].start >= 2.0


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
    assert "Barcelona in a 4-3-3 (say it in words: 'cuatro tres tres')" in facts
    short = _facts_block(m)
    assert "SUBSTITUTION" not in short and "4-3-3" not in short


def test_an_unknown_formation_is_declared_unknown():
    facts = _facts_block(_match(home_lineup=_xi("Barcelona")), full=True)
    assert "Barcelona, formation NOT known (never state one)" in facts


def test_changes_do_not_stand_in_for_missing_goals():
    """A score, the changes and no scorer: the goals are unknown, not absent."""
    facts = _facts_block(_match(goals=[]), full=True)
    assert "No goal-scorer, minute or card detail is available" in facts
    assert "SUBSTITUTION" in facts


def test_the_changes_get_room_of_their_own():
    quiet = _match(subs=[], home_lineup=None, away_lineup=None)
    assert _length_for(_match(), "full").startswith(_length_for(quiet, "full"))
    assert "1 short clause for the substitutions" in _length_for(_match(), "full")
    assert _max_tokens_for(_match(), "full") > _max_tokens_for(quiet, "full")
    assert _length_for(_match(), "digest_short") == _length_for(quiet, "digest_short")


def test_the_fact_check_accepts_them_being_told():
    assert facts_check(_match(venue="Camp Nou"), " ".join(TOLD)) == {"ok": True, "issues": []}


def test_a_formation_in_digits_is_not_a_score():
    text = " ".join(TOLD[:-2]) + " Termina 2-0, con el Barcelona fiel a su 4-3-3."
    assert facts_check(_match(venue="Camp Nou"), text)["ok"]


def test_a_coach_is_still_an_invention():
    text = " ".join(TOLD) + " Gran noche del equipo dirigido por Carlo Ancelotti."
    assert not facts_check(_match(venue="Camp Nou"), text)["ok"]
