"""The goal diagram may only draw what ESPN's sentence says.

Every goal in the match cache is written in one fixed grammar — foot or head,
where it was struck from, the corner it went in, the assist and how the move
began — and the reel turns it into a drawing of the shot. A diagram is a claim
in picture form, so anything the sentence does not state must come back unset
and be left out, never filled with a plausible default.
"""

from pipeline import goal_play
from pipeline.goal_play import parse

LAPORTE = ("Goal! Athletic Club 1, Real Madrid 0. Aymeric Laporte (Athletic Club) "
           "header from the centre of the box to the top right corner. Assisted by "
           "Alex Berenguer with a cross following a corner.")


def test_an_open_play_header_with_its_assist():
    p = parse(LAPORTE)
    assert (p.body, p.origin, p.placement) == ("head", "box_centre", "top_right")
    assert (p.assist, p.assist_type, p.situation) == ("Alex Berenguer", "cross", "corner")
    assert p.drawable
    assert goal_play.chip_rows(p) == [["De cabeza", "Centro del área"],
                                      ["Escuadra derecha", "Tras córner"]]
    assert goal_play.assist_line(p) == "Asistencia de Alex Berenguer (centro)"


def test_the_move_can_be_named_on_the_shot_instead_of_the_assist():
    p = parse("Goal! Athletic Club 1, Real Madrid 1. Dean Huijsen (Real Madrid) left "
              "footed shot from the centre of the box to the bottom right corner "
              "following a corner.")
    assert (p.body, p.placement, p.situation, p.assist) == ("left", "bottom_right", "corner", "")


def test_a_penalty_is_struck_from_the_spot():
    p = parse("Goal! Levante 0, Barcelona 3. Lamine Yamal (Barcelona) converts the "
              "penalty with a left footed shot to the bottom left corner.", "Penalty")
    assert (p.body, p.origin, p.placement) == ("left", "penalty", "bottom_left")


def test_a_direct_free_kick_is_placed_outside_the_area_and_nowhere_more_precise():
    p = parse("Goal! AEK Athens 1, LASK 0. Razvan Marin (AEK Athens) from a free kick "
              "with a right footed shot to the top right corner.")
    assert (p.origin, p.placement) == ("free_kick", "top_right")


def test_an_own_goal_has_no_shot_to_draw():
    p = parse("Own Goal by Diego Villares, Deportivo de A Coruña. Deportivo de A "
              "Coruña 1, Athletic Club 1.", "Own Goal")
    assert p.own_goal and not p.drawable


def test_a_goal_without_a_description_draws_nothing():
    """The lower Catalan tiers carry scorer and minute only."""
    p = parse("", "Normal Goal")
    assert not p.drawable
    assert goal_play.chip_rows(p) == [] and goal_play.assist_line(p) == ""


def test_an_unknown_origin_is_not_guessed():
    p = parse("Goal! A 1, B 0. X (A) right footed shot from the moon to the top right corner.")
    assert p.origin is None and not p.drawable
