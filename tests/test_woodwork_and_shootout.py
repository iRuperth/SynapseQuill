"""Shots off the woodwork get a scene of their own, and a penalty shoot-out is
shown kick by kick.

FC Cartagena 1-1 Sevilla: two shots off the bar, at 10 and 74, were told over
whatever was on screen, and its last booking stayed up through all five kicks
of the shoot-out.
"""

from agents.guardrail import facts_check
from pipeline import goal_play, narrator
from pipeline.data_sources.espn import _shootout, _woodwork
from pipeline.match_monitor import Card, Goal, Kick, Match, Woodwork
from pipeline.match_scenes import ReelRenderer
from pipeline.scene_timeline import build, events_in_order

EJUKE = ("Chidera Ejuke (Sevilla) hits the bar with a right footed shot from outside the box. "
         "Assisted by Nico Guillén.")
MORENO = ("Marcos Moreno (Cartagena) hits the bar with a header from the centre of the box. "
          "Assisted by Pablo De Blasis with a cross.")
KICKS = [Kick("Pablo de Blasis", "FC Cartagena", False, 1), Kick("Adrian Corral", "FC Cartagena", False, 2),
         Kick("Marcos Moreno", "FC Cartagena", False, 3), Kick("Ibán", "FC Cartagena", False, 4),
         Kick("Giorgi Kochorashvili", "Sevilla", True, 1), Kick("Juan Iglesias", "Sevilla", False, 2),
         Kick("Lucas Stassin", "Sevilla", True, 3)]


def _match(**kw):
    return Match(**{**dict(
        fixture_id=401938072, status="PEN", home="FC Cartagena", away="Sevilla", home_goals=1,
        away_goals=1, home_pens=0, away_pens=2, venue="Estadio Cartagonova",
        goals=[Goal("Manu Bueno", "Sevilla", "42", "Normal Goal"),
               Goal("Ibán Ribeiro", "FC Cartagena", "85", "Normal Goal")],
        cards=[Card("Daniel Perejón", "FC Cartagena", "120", "Yellow")],
        woodwork=[Woodwork("Chidera Ejuke", "Sevilla", "10", "bar", EJUKE),
                  Woodwork("Marcos Moreno", "FC Cartagena", "74", "bar", MORENO)],
        shootout=list(KICKS)), **kw})


def _cues(*sentences):
    cues, t = [], 0.0
    for sentence in sentences:
        d = len(sentence.split()) / 2.8
        cues.append({"start": t, "end": t + d, "text": sentence})
        t += d + 0.25
    return cues, t


TOLD = ("Resumen del partido entre el FC Cartagena y el Sevilla en el Estadio Cartagonova.",
        "Al 10, Chidera Ejuke prueba desde fuera del área y el balón se estrella en el larguero.",
        "Al 42, Manu Bueno remata con la izquierda, ¡GOOOL!",
        "En el 74, Marcos Moreno cabecea y la pelota pega en el larguero.",
        "Al 85, Ibán Ribeiro empuja a quemarropa, ¡GOOOL!",
        "Al 120, amarilla para Daniel Perejón.",
        "En la tanda de penaltis el Cartagena falla los cuatro y el Sevilla marca dos.",
        "Y termina 1 a 1; el Sevilla pasa 0-2 en los penaltis.",
        "¿Quién merecía avanzar? ¡Comenten y síguenos!")


def test_the_commentary_gives_the_woodwork_and_not_a_penalty_off_the_post():
    summary = {"commentary": [
        {"time": {"displayValue": "10'"}, "text": EJUKE},
        {"time": {"displayValue": "74'"}, "text": MORENO},
        {"time": {"displayValue": "60'"},
         "text": "Penalty missed! Still Cartagena 0, Sevilla 1. Ibán (Cartagena) hits the right post."}]}
    got = _woodwork(summary, "FC Cartagena", "Sevilla")
    assert [(w.minute, w.player, w.team, w.part) for w in got] == [
        ("10", "Chidera Ejuke", "Sevilla", "bar"), ("74", "Marcos Moreno", "FC Cartagena", "bar")]


def test_the_shootout_is_read_kick_by_kick_with_the_squad_names():
    summary = {"rosters": [{"roster": [{"athlete": {"id": "1", "displayName": "Adrián Corral"}}]}],
               "shootout": [{"team": "FC Cartagena", "shots": [
                   {"playerId": "1", "player": "Adrian Corral", "shotNumber": 1, "didScore": False}]},
                   {"team": "Sevilla", "shots": [
                       {"playerId": "2", "player": "Lucas Stassin", "shotNumber": 1, "didScore": True}]}]}
    assert _shootout(summary, "FC Cartagena", "Sevilla") == [
        Kick("Adrián Corral", "FC Cartagena", False, 1), Kick("Lucas Stassin", "Sevilla", True, 1)]


def test_the_sentence_says_where_it_was_struck_and_what_it_hit():
    play = goal_play.parse_woodwork(MORENO)
    assert (play.part, play.body, play.origin, play.assist, play.assist_type) == (
        "bar", "head", "box_centre", "Pablo De Blasis", "cross")
    post = goal_play.parse_woodwork("X (A) hits the left post with a left footed shot from the "
                                    "left side of the box.")
    assert post.where == "Al palo izquierdo" and post.target[0] == -1.0


def test_each_shot_off_the_bar_gets_its_scene_at_its_word_and_the_shootout_its_own():
    m = _match()
    assert [k for k, _ in events_in_order(m)].count("woodwork") == 2
    cues, total = _cues(*TOLD)
    scenes = build(m, cues, total)
    kinds = [s.kind for s in scenes]
    assert kinds.count("woodwork") == 2
    assert kinds.index("shootout") == kinds.index("final") - 1
    first = next(s for s in scenes if s.kind == "woodwork")
    assert cues[1]["start"] < first.impact < cues[1]["end"]          # on "larguero"
    assert first.score_before == first.score_after == (0, 0)
    shoot = next(s for s in scenes if s.kind == "shootout")
    assert abs(shoot.start - cues[6]["start"]) < 1.0
    final = next(s for s in scenes if s.kind == "final")
    assert final.start >= cues[7]["start"] - 0.5


def test_both_scenes_draw():
    m = _match()
    cues, total = _cues(*TOLD)
    scenes = build(m, cues, total)
    r = ReelRenderer(m, scenes, 1080, 1920, total)
    for s in scenes:
        if s.kind in ("woodwork", "shootout"):
            for t in (s.start + 0.2, (s.start + s.end) / 2, s.end - 0.05):
                assert r.make_frame(t).shape == (1920, 1080, 3)


def test_the_narrator_is_given_them_and_the_check_accepts_their_names():
    m = _match()
    facts = narrator._facts_block(m)
    assert "minute 10: SHOT OFF THE BAR by Chidera Ejuke" in facts
    assert "Giorgi Kochorashvili scored" in facts and "Pablo de Blasis missed" in facts
    told = " ".join(TOLD[1:6]) + (" En la tanda marcan Giorgi Kochorashvili y Lucas Stassin. "
                                  "Y termina 1 a 1.")
    assert not any("never mentions" in i for i in facts_check(m, told)["issues"])


def test_a_shot_off_the_post_is_not_told_as_off_the_bar():
    """CE Europa 1-0 Málaga: Adrià Padillo's shot off the right post went out as
    "golpea el larguero", over a scene saying "¡AL PALO!"."""
    m = Match(9, "FT", "CE Europa", "Málaga", 1, 0, woodwork=[Woodwork(
        "Adrià Padillo", "CE Europa", "74", "right post",
        "Adrià Padillo (CE Europa) hits the right post with a right footed shot from the "
        "right side of the box.")], goals=[Goal("Khalid Noureddine", "CE Europa", "81",
                                                "Normal Goal")])
    wrong = ("Al minuto 74 Adrià Padillo golpea el larguero con un disparo de derecha. "
             "Al 81, Khalid Noureddine marca de cabeza, ¡GOOOL! Y termina 1-0.")
    assert any("post (palo)" in i for i in facts_check(m, wrong)["issues"])
    right = wrong.replace("golpea el larguero", "estrella el balón en el palo")
    assert not any("palo" in i or "larguero" in i for i in facts_check(m, right)["issues"])
    assert "saying it hit el palo" in narrator._facts_block(m)
