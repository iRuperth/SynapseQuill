"""What the narrator of a Spanish reel is given and asked for.

It tells the goals, the penalties and the shots off the woodwork. The opening,
the elevens, the bookings, the changes, the MVP and the goodbye are read out
from the data, so it is neither handed them nor asked for them — and what it is
handed says what each goal meant, how to lead into each minute and the sentence
to end on, because told only to "vary" and to "feel" it did neither.
"""

import re

import pytest

from agents.guardrail import facts_check
from pipeline import narrator
from pipeline.match_monitor import Card, Goal, Match, MissedPenalty, Sub
from pipeline.narrator import _facts_block, _length_for, closing_line, goal_meanings


def _goal(player, team, minute, kind="Normal Goal", how=""):
    return Goal(player, team, minute, kind, how)


def _match(h, a, goals=(), **kw):
    return Match(kw.pop("fixture_id", "copa-401938069"), kw.pop("status", "FT"), "Sant Andreu",
                 "Valencia", h, a, goals=list(goals), **kw)


COMEBACK = [_goal("Alexis García", "Sant Andreu", "31"), _goal("Hugo Duro", "Valencia", "58"),
            _goal("Hugo Duro", "Valencia", "90+1", "Penalty")]


def _means(match):
    by_goal = goal_meanings(match)
    return [by_goal[id(g)] for g in match.goals]


def test_each_goal_comes_with_what_it_did_to_the_match():
    first, level, turned = _means(_match(1, 2, COMEBACK))
    assert first == "the first goal of the match"
    assert level.startswith("THE EQUALISER — it levels the match for Valencia")
    assert turned.startswith("it COMPLETES THE COMEBACK — Valencia were behind and now lead, "
                             "in the closing minutes")
    assert turned.endswith("it is Hugo Duro's SECOND goal of the match (a 'doblete')")


def test_a_lead_that_grows_is_counted_and_a_third_goal_is_a_hat_trick():
    rout = [_goal("A", "Valencia", "5"), _goal("A", "Valencia", "20"),
            _goal("B", "Sant Andreu", "30"), _goal("A", "Valencia", "70")]
    one, two, back, three = _means(_match(1, 3, rout))
    assert two.startswith("it extends Valencia's lead: their goal number 2")
    assert "a 'doblete'" in two and "a hat-trick" in three and "tercer" not in three
    assert back == "it pulls one back for Sant Andreu" and "doblete" not in one


def test_ahead_again_is_not_a_comeback_and_an_own_goal_is_nobodys_second():
    goals = [_goal("A", "Sant Andreu", "5"), _goal("B", "Valencia", "20"),
             _goal("C", "Sant Andreu", "40"), _goal("C", "Valencia", "60", "Own Goal")]
    _, _, again, own = _means(_match(2, 2, goals))
    assert again == "it puts Sant Andreu ahead again"
    assert own == "THE EQUALISER — it levels the match for Valencia"


def test_goals_that_do_not_add_up_mean_nothing():
    """A feed with only some of the scorers: no meaning is claimed on a guess."""
    assert goal_meanings(_match(3, 0, [_goal("A", "Sant Andreu", "5")])) == {}


def test_the_reels_narrator_is_not_handed_the_bookings():
    m = _match(1, 2, COMEBACK, cards=[Card("Javi Gómez", "Sant Andreu", "57", "Yellow")],
               subs=[Sub("X", "Y", "Valencia", "60")],
               notes=["57 · VAR Decision: Card upgraded Javi Gómez (Sant Andreu)."])
    said = _facts_block(m, stats=False, cards=False, voice=True)
    assert "Javi Gómez" not in said and "card" not in said.lower()
    # The judge and the written texts still have them.
    assert "Yellow card for Javi Gómez" in _facts_block(m)
    assert "Card upgraded Javi Gómez" in _facts_block(m)


def test_each_minute_comes_with_a_way_of_saying_it_and_they_differ():
    goals = [_goal(f"P{i}", "Valencia", str(10 * i + 3)) for i in range(6)]
    said = _facts_block(_match(0, 6, goals), cards=False, voice=True)
    forms = re.findall(r'minute (\d+) \[say this minute as: "([^"]+)"\]', said)
    assert [m for m, _ in forms] == ["3", "13", "23", "33", "43", "53"]
    assert all(re.search(rf"\b{m}\b", form) for m, form in forms)
    assert len({re.sub(r"\d+", "N", form) for _, form in forms}) == 6
    assert all(a != b for a, b in zip(forms, forms[1:], strict=False))
    assert "say this minute as" not in _facts_block(_match(0, 6, goals))


def test_added_time_is_led_into_plainly():
    said = _facts_block(_match(1, 2, COMEBACK), cards=False, voice=True)
    form = re.search(r'minute 90\+1 \[say this minute as: "([^"]+)"\]', said).group(1)
    assert form in ("en el 90+1", "ya en el 90+1", "minuto 90+1")


def test_how_a_penalty_came_about_is_told_with_the_penalty_a_minute_later():
    """Sant Andreu 1-2 Valencia: the foul at 57, the kick at 58. As notes of
    their own the foul was told in one sentence and the penalty in another."""
    m = _match(0, 0, missed_pens=[MissedPenalty("Pepelu", "Valencia", "58", "woodwork")],
               notes=["57 · Penalty conceded by Javi Gómez (Sant Andreu) after a foul in the "
                      "penalty area.",
                      "57 · Penalty Valencia. Hugo Duro draws a foul in the penalty area."])
    said = _facts_block(m)
    line = next(ln for ln in said.splitlines() if "PENALTY NOT SCORED" in ln)
    assert line.strip().startswith("- minute 58: PENALTY NOT SCORED — taken by Pepelu")
    assert "Penalty conceded by Javi Gómez" in line and "wins the penalty" in line
    assert "minute 57" not in said


def test_one_var_decision_is_one_note():
    """Atalanta 4-0 Mjällby: "el VAR anula el gol… Al 77 el VAR confirma que no
    hay gol", the same decision at 76 and at 77."""
    m = _match(1, 0, [_goal("A", "Sant Andreu", "5")], notes=[
        "76 · GOAL OVERTURNED BY VAR: Jacob Bergström (Valencia) scores but the goal is ruled "
        "out after a VAR review.",
        "77 · VAR Decision: No Goal Sant Andreu 1-0 Valencia.",
        "88 · VAR Decision: No Goal Sant Andreu 1-0 Valencia."])
    said = _facts_block(m)
    assert said.count("VAR") == 3 and "minute 77" not in said and "minute 88" in said


@pytest.mark.parametrize("fixture_id", ["a", "b", "c", "d", "e", "f", "g", "h"])
def test_the_closing_sentence_is_the_final_score_whichever_way_it_is_said(fixture_id):
    m = _match(1, 2, COMEBACK, fixture_id=fixture_id)
    line = closing_line(m)
    assert facts_check(m, f"Al 31 marca Alexis García, ¡GOOOL! Al 58 marca Hugo Duro, ¡GOOOL! "
                          f"Al 90+1, Hugo Duro marca de penalti, ¡GOOOL! {line}")["ok"]
    assert f'word for word: "{line}"' in _facts_block(m, cards=False, voice=True)
    pens = _match(1, 1, COMEBACK[:2], fixture_id=fixture_id, status="PEN", home_pens=4,
                  away_pens=2)
    assert closing_line(pens).endswith("; el Sant Andreu pasa 4-2 en los penaltis.")
    assert facts_check(pens, "Al 31 marca Alexis García, ¡GOOOL! Al 58 marca Hugo Duro, "
                             f"¡GOOOL! {closing_line(pens)}")["ok"]


def test_the_closing_sentences_are_four_and_the_reel_knows_them_all():
    """The final card comes up on the word that says the match is over."""
    from pipeline.scene_timeline import _FINAL_WORDS, _tok
    lines = {closing_line(_match(1, 2, COMEBACK, fixture_id=n)) for n in range(40)}
    assert len(lines) == 4
    assert all({_tok(w) for w in line.split()} & _FINAL_WORDS for line in lines)


def _asked(monkeypatch, match, **kw):
    asked = {}
    monkeypatch.setattr(narrator, "call_llm",
                        lambda messages, **k: asked.setdefault("m", messages) and "ok")
    narrator.narrate(match, **kw)
    return [m["content"] for m in asked["m"]]


def test_the_spanish_reel_asks_for_no_bookings_and_no_goodbye(monkeypatch):
    m = _match(1, 2, COMEBACK, cards=[Card("Javi Gómez", "Sant Andreu", "57", "Yellow")])
    system, user = _asked(monkeypatch, m)
    assert "Do NOT mention any card" in system and "ONE CARD = ONE MENTION" not in system
    assert "NO call to action" in system and "Javi Gómez" not in user
    assert "FEELING, FROM THE MATCH ITSELF" in system and "what it means" in user
    assert "'penal'" in system and "say 'penal' on" not in system        # it is "penalti"
    assert "EPIC, goosebumps" not in system


def test_another_language_and_a_digest_keep_their_bookings(monkeypatch):
    m = _match(1, 2, COMEBACK, cards=[Card("Javi Gómez", "Sant Andreu", "57", "Yellow")])
    system, user = _asked(monkeypatch, m, language="en")
    assert "ONE CARD = ONE MENTION" in system and "SUBSCRIBE" in system
    assert "Yellow card for Javi Gómez" in user and "say this minute as" not in user
    system, user = _asked(monkeypatch, m, style="digest_short")
    assert "ONE CARD = ONE MENTION" in system and "Yellow card for Javi Gómez" in user


def test_its_length_is_counted_from_what_it_tells():
    quiet = _match(1, 0, [_goal("A", "Sant Andreu", "5")])
    busy = _match(1, 0, [_goal("A", "Sant Andreu", "5")],
                  cards=[Card(f"C{i}", "Valencia", str(i + 10), "Yellow") for i in range(9)])
    many = _match(0, 6, [_goal(f"P{i}", "Valencia", str(i + 10)) for i in range(6)])
    assert _length_for(busy, "full", voice=True) == _length_for(quiet, "full", voice=True)

    def words(m):
        return int(re.search(r"About (\d+)-", _length_for(m, "full", voice=True)).group(1))
    assert words(many) > 3 * words(quiet)


def test_a_reel_that_ran_long_is_given_a_ceiling(monkeypatch):
    system, _ = _asked(monkeypatch, _match(1, 2, COMEBACK), max_words=90)
    assert "AT MOST 90 words" in system and "About " not in system.split("STRICT:")[1]
