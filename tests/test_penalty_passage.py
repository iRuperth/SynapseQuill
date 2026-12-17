"""One minute, one passage of play, in the order it happened.

Real Ávila 1-3 Real Madrid, 90+1: Éder Militão fouls Darius Fustos in the box,
Fustos hits the bar, and the ball goes in off Andrii Lunin. The reel told it as
the own goal, then the miss, then who had drawn the penalty, then who had given
it away — four sentences, each opening "Al minuto 90+1". Goals were put before
misses within a minute, the notes on how the penalty came about after both, and
the own goal was handed over as "own goal for Real Madrid".
"""

from agents.guardrail import facts_check
from pipeline.data_sources.espn import EspnSource, _missed_penalties
from pipeline.match_monitor import Goal, Match, MissedPenalty
from pipeline.narrator import _facts_block
from pipeline.scene_timeline import events_in_order

SUMMARY = {"keyEvents": [
    {"type": {"text": "Penalty - Hit Woodwork"}, "clock": {"displayValue": "90'+1'"},
     "team": {"displayName": "Real Ávila"},
     "participants": [{"athlete": {"displayName": "Darius Fustos"}}],
     "text": "Penalty missed! Still Real Ávila 0, Real Madrid 3. Darius Fustos (Real Ávila) "
             "hits the bar with a right footed shot."},
    {"type": {"text": "Own Goal"}, "scoringPlay": True, "clock": {"displayValue": "90'+1'"},
     "team": {"displayName": "Real Madrid"},
     "participants": [{"athlete": {"displayName": "Andrii Lunin"}}],
     "text": "Own Goal by Andrii Lunin, Real Madrid. Real Ávila 1, Real Madrid 3."},
]}


def test_espn_events_keep_its_order_of_play():
    miss = _missed_penalties(SUMMARY)[0]
    goals, _ = EspnSource._events(SUMMARY)
    assert (miss.player, miss.seq) == ("Darius Fustos", 0)
    assert (goals[0].player, goals[0].seq) == ("Andrii Lunin", 1)


def _match(seq=True):
    def at(n):
        return n if seq else -1
    return Match(
        fixture_id="copadelrey-401938083", status="FT", home="Real Ávila", away="Real Madrid",
        home_goals=1, away_goals=3,
        goals=[Goal("Denzel Dumfries", "Real Madrid", "5", "Normal Goal", seq=at(1)),
               Goal("Carlos Espí", "Real Madrid", "63", "Normal Goal", seq=at(4)),
               Goal("Vinícius Júnior", "Real Madrid", "74", "Normal Goal", seq=at(6)),
               Goal("Andrii Lunin", "Real Madrid", "90+1", "Own Goal", seq=at(9))],
        missed_pens=[MissedPenalty("Darius Fustos", "Real Ávila", "90+1", "woodwork",
                                   description="Penalty missed! Darius Fustos (Real Ávila) "
                                               "hits the bar with a right footed shot.",
                                   seq=at(8))],
        notes=["90+1 · Penalty Real Ávila. Darius Fustos draws a foul in the penalty area.",
               "90+1 · Penalty conceded by Éder Militão (Real Madrid) after a foul in the "
               "penalty area."])


def test_within_a_minute_the_miss_comes_before_its_rebound():
    order = [(kind, ev.player) for kind, ev in events_in_order(_match())]
    assert order[-2:] == [("miss", "Darius Fustos"), ("goal", "Andrii Lunin")]
    # With no order of play from the source, the old order stands.
    order = [(kind, ev.player) for kind, ev in events_in_order(_match(seq=False))]
    assert order[-2:] == [("goal", "Andrii Lunin"), ("miss", "Darius Fustos")]


def test_the_minute_is_one_passage_with_the_penalty_told_once_and_whole():
    facts = _facts_block(_match())
    lines = [ln for ln in facts.splitlines() if "90+1" in ln]
    assert len(lines) == 1 and "ONE PASSAGE OF PLAY" in lines[0]
    line = lines[0]
    # The penalty first, how it came about inside it, then the own goal.
    assert line.index("PENALTY NOT SCORED") < line.index("is brought down in the penalty area") \
        < line.index("Penalty conceded by Éder Militão") < line.index("OWN GOAL")
    # ESPN's "draws a foul" was told as "dibuja la falta".
    assert "draws a foul" not in facts
    assert "NOTE (tell it here" not in facts
    assert "Andrii Lunin (of Real Madrid) puts the ball into his own net; it counts for " \
           "Real Ávila" in line


def test_a_missed_penalty_told_as_converted_is_refused():
    told = ("Al 90+1, penalti para el Real Ávila; Darius Fustos convierte el tiro con la "
            "derecha, pero el balón se queda pegado en el travesaño. Termina 1-3.")
    assert any("Darius Fustos did NOT score" in i for i in facts_check(_match(), told)["issues"])
    right = ("Al 90+1, Éder Militão derriba a Darius Fustos en el área; Fustos lanza el "
             "penalti y lo estrella en el larguero, y el rechace entra tras tocar en Lunin. "
             "Termina 1-3.")
    assert not any("did NOT score" in i for i in facts_check(_match(), right)["issues"])
