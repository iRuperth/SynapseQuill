"""An own goal counts for the side it is filed under.

ESPN files an own goal under the side CREDITED with it — all 61 in the match
cache, e.g. "Own Goal by Diego Villares, Deportivo de A Coruña" tagged Athletic
Club — and the federation actas do the same by column. narrator._was_comeback
flipped it to the other side, so a match with an own goal could be narrated as
a comeback it never was, and the reel drew Deportivo-Athletic's 85th-minute
equaliser as "a favor de Deportivo".
"""

from pipeline.match_monitor import Goal, Match
from pipeline.narrator import _was_comeback
from pipeline.scoreline import credited_side, running_scores, side_of


def _match(goals, hg, ag, home="Deportivo", away="Athletic Club"):
    return Match(fixture_id=1, status="FT", home=home, away=away,
                 home_goals=hg, away_goals=ag, goals=goals)


NSONGO = Goal(player="Bil Nsongo", team="Deportivo", minute="19", kind="Normal Goal")
VILLARES = Goal(player="Diego Villares", team="Athletic Club", minute="85", kind="Own Goal")


def test_the_own_goal_counts_for_the_side_it_is_filed_under():
    m = _match([NSONGO, VILLARES], 1, 1)
    assert credited_side(m, VILLARES) == "Athletic Club"
    events = [("goal", NSONGO), ("goal", VILLARES)]
    assert running_scores(m, events) == [((0, 0), (1, 0)), ((1, 0), (1, 1))]


def test_a_feed_filing_own_goals_by_scorer_is_still_read_right():
    """Only the scorer's-side reading adds up to 1-1 here, so it is the one used."""
    flipped = Goal(player="Diego Villares", team="Deportivo", minute="85", kind="Own Goal")
    m = _match([NSONGO, flipped], 1, 1)
    assert credited_side(m, flipped) == "Athletic Club"


def test_goals_that_do_not_add_up_give_no_running_score():
    """A feed with only some of the scorers: no score is better than a wrong one."""
    m = _match([NSONGO], 3, 1)
    assert running_scores(m, [("goal", NSONGO)]) is None
    assert credited_side(m, NSONGO) is None


def test_cards_leave_the_score_alone():
    from pipeline.match_monitor import Card
    card = Card(player="Aitor Paredes", team="Athletic Club", minute="56", color="Yellow")
    m = _match([NSONGO, VILLARES], 1, 1)
    assert running_scores(m, [("goal", NSONGO), ("card", card), ("goal", VILLARES)])[1] \
        == ((1, 0), (1, 0))


def test_side_names_match_on_their_words_not_on_equality():
    m = _match([], 0, 0)
    assert side_of(m, "Deportivo de A Coruña") == "Deportivo"
    assert side_of(m, "Athletic") == "Athletic Club"
    assert side_of(_match([], 0, 0, home="Real Madrid", away="Getafe"), "Real Sociedad") is None


def test_an_own_goal_equaliser_then_a_winner_is_a_comeback():
    """Down 0-1, level through the visitors' own goal, won 2-1: a comeback. With
    the old flip the own goal went to the visitors and it was not one."""
    m = _match([Goal("Ana", "Athletic Club", "10", "Normal Goal"),
                Goal("Bea", "Deportivo", "50", "Own Goal"),
                Goal("Cris", "Deportivo", "80", "Normal Goal")], 2, 1)
    assert _was_comeback(m)


def test_an_early_own_goal_in_your_favour_is_not_a_deficit():
    """1-0 up through the visitors' own goal, pegged back, won 2-1: Deportivo
    never trailed. The old flip scored the own goal 0-1 and called the win a
    remontada — a claim the narration and the comment question then repeated."""
    m = _match([Goal("Bea", "Deportivo", "10", "Own Goal"),
                Goal("Ana", "Athletic Club", "30", "Normal Goal"),
                Goal("Cris", "Deportivo", "80", "Normal Goal")], 2, 1)
    assert not _was_comeback(m)


def test_the_narrator_is_told_the_score_each_goal_leaves():
    """Left to count ten goals itself, the model finished Rōnin FC 10-0 San
    Lorenzo on "8-0" — twice. The facts now carry the running score."""
    from pipeline.narrator import _facts_block
    goals = [Goal(f"Jugador {i}", "Rōnin FC", str(10 + i), "Normal Goal") for i in range(10)]
    m = Match(fixture_id=1, status="FT", home="Rōnin FC", away="San Lorenzo",
              home_goals=10, away_goals=0, goals=goals)
    facts = _facts_block(m)
    assert "(score now Rōnin FC 1-0 San Lorenzo)" in facts
    assert "(score now Rōnin FC 10-0 San Lorenzo)" in facts


def test_no_running_score_is_stated_when_the_goals_do_not_add_up():
    from pipeline.narrator import _facts_block
    m = Match(fixture_id=1, status="FT", home="Rōnin FC", away="San Lorenzo",
              home_goals=3, away_goals=0,
              goals=[Goal("Jugador", "Rōnin FC", "12", "Normal Goal")])
    assert "score now" not in _facts_block(m)
